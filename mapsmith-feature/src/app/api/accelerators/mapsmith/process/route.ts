import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { getConfig, touchProcess, touchValidation } from '@/lib/mapsmith/persist';
import { parseFileAsync } from '@/lib/mapsmith/parser';
import { conform, detectDrift, toCsv, toJson, type ConformedData } from '@/lib/mapsmith/engine';
import { toParquetBuffer } from '@/lib/mapsmith/parquet';
import { validateConformedRows } from '@/lib/mapsmith/validate';
import { isAdlsConfiguredAsync, writeBufferToAdls } from '@/lib/mapsmith/adls';
import type { FileMapperConfig } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 120;

function safeSegment(s: string): string {
  return s.replace(/[^A-Za-z0-9._-]+/g, '_').replace(/^_+|_+$/g, '') || 'item';
}

export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const form = await req.formData();
    const entry = form.get('file');
    const configId = form.get('configId');
    const allowDrift = form.get('allowDrift') === 'true';
    if (!entry || typeof entry === 'string' || typeof (entry as { arrayBuffer?: unknown }).arrayBuffer !== 'function') {
      return NextResponse.json({ error: 'No file uploaded. Expected field "file".' }, { status: 400 });
    }
    if (typeof configId !== 'string') {
      return NextResponse.json({ error: 'Missing "configId".' }, { status: 400 });
    }

    const config = await getConfig(configId);
    if (!config) return NextResponse.json({ error: 'Configuration not found.' }, { status: 404 });

    const mapper = config.fileMapperConfig as unknown as FileMapperConfig;
    const file = entry as { name?: string; arrayBuffer: () => Promise<ArrayBuffer> };
    const filename = typeof file.name === 'string' ? file.name : 'incoming';
    const buffer = Buffer.from(await file.arrayBuffer());

    let conformed: ConformedData;
    const drift = { driftDetected: false, details: [] as string[] };
    {
      const parsed = await parseFileAsync(buffer, mapper.source);
      const d = detectDrift(mapper, parsed.header);
      if (d.driftDetected && !allowDrift) {
        return NextResponse.json(
          {
            driftDetected: true,
            driftDetails: d.details,
            message: 'Incoming file structure does not match the saved mapper. Review required before processing.',
          },
          { status: 409 }
        );
      }
      drift.driftDetected = d.driftDetected;
      drift.details = d.details;
      conformed = conform(mapper, parsed);
    }
    const report = validateConformedRows(mapper, conformed.header, conformed.rows);

    // Honor the file-level policy.
    if (
      mapper.validationPolicy?.onFileFailure === 'rejectFile' &&
      report.errorRatePct > (mapper.validationPolicy?.maxErrorThresholdPct ?? 100)
    ) {
      await touchValidation(config.id);
      return NextResponse.json(
        {
          rejected: true,
          reason: `Error rate ${report.errorRatePct}% exceeds threshold ${mapper.validationPolicy.maxErrorThresholdPct}%.`,
          validation: report,
        },
        { status: 422 }
      );
    }

    const output = mapper.output ?? {};
    if (!(await isAdlsConfiguredAsync(output.storageProfile))) {
      await touchValidation(config.id);
      return NextResponse.json(
        {
          error: output.storageProfile
            ? `Storage profile "${output.storageProfile}" is not configured in App Settings.`
            : 'Default ADLS store not configured (set ADLS_CONNECTION_STRING or ADLS_ACCOUNT_NAME + key/SAS).',
          validation: report,
          rowsConformed: conformed.rows.length,
        },
        { status: 501 }
      );
    }

    // Serialize to the configured output format (defaults to parquet).
    const format = output.format ?? 'parquet';
    let payload: Buffer;
    let ext: string;
    try {
      if (format === 'csv') {
        payload = Buffer.from(toCsv(conformed), 'utf-8');
        ext = 'csv';
      } else if (format === 'json') {
        payload = Buffer.from(toJson(conformed), 'utf-8');
        ext = 'json';
      } else {
        payload = await toParquetBuffer(mapper, conformed);
        ext = 'parquet';
      }
    } catch (err) {
      await touchValidation(config.id);
      const message = err instanceof Error ? err.message : String(err);
      return NextResponse.json({ error: `Could not serialize output: ${message}`, validation: report }, { status: 500 });
    }

    const stamp = new Date().toISOString().replace(/[:.]/g, '-');
    const base = safeSegment(filename.replace(/\.[^.]+$/, ''));
    // Per-provider base path (output.adlsPath) is prepended; fall back to provider/fileType folders.
    const relativePath = output.adlsPath
      ? `${stamp}_${base}.${ext}`
      : `${safeSegment(config.providerName)}/${config.fileType}/${stamp}_${base}.${ext}`;

    let write;
    try {
      write = await writeBufferToAdls(relativePath, payload, {
        storageProfile: output.storageProfile,
        filesystem: output.adlsFilesystem,
        basePath: output.adlsPath,
      });
    } catch (err) {
      await touchValidation(config.id);
      const message = err instanceof Error ? err.message : String(err);
      return NextResponse.json({ error: message, validation: report }, { status: 502 });
    }
    await touchProcess(config.id);

    return NextResponse.json({
      outputPath: write.path,
      bytesWritten: write.bytesWritten,
      rowsWritten: conformed.rows.length,
      format,
      validation: report,
      driftDetected: drift.driftDetected,
      driftDetails: drift.details,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Processing failed: ${message}` }, { status: 500 });
  }
}
