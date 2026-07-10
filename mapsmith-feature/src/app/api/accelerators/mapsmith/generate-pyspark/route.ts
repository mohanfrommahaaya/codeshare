import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { generatePySpark, generateNotebook } from '@/lib/mapsmith/pyspark';
import { getConfig, getLookupByName } from '@/lib/mapsmith/persist';
import type { FileMapperConfig } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

interface Body {
  mapper?: FileMapperConfig;
  configId?: string;
  sourcePath?: string;
  targetPath?: string;
  format?: string;
}

/** Generate downloadable PySpark (Microsoft Fabric) code from a mapper. */
export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const body = (await req.json()) as Body;
    let mapper = body.mapper;
    if (!mapper && body.configId) {
      const config = await getConfig(body.configId);
      if (!config) return NextResponse.json({ error: 'Configuration not found.' }, { status: 404 });
      mapper = config.fileMapperConfig as unknown as FileMapperConfig;
    }
    if (!mapper) {
      return NextResponse.json({ error: 'Provide a mapper or configId.' }, { status: 400 });
    }

    // Fetch lookup data referenced by the mapper, to embed + join in the generated code.
    const lookupData: Record<string, { columns: string[]; rows: string[][] }> = {};
    for (const join of mapper.lookups ?? []) {
      if (lookupData[join.lookupName]) continue;
      const lk = await getLookupByName(join.lookupName);
      if (lk) {
        lookupData[join.lookupName] = {
          columns: lk.columns as unknown as string[],
          rows: lk.rows as unknown as string[][],
        };
      }
    }

    const genOpts = {
      sourcePath: body.sourcePath,
      targetPath: body.targetPath,
      format: body.format,
      lookupData,
    };
    const code = generatePySpark(mapper, genOpts);
    const notebook = generateNotebook(mapper, genOpts);
    const base = (mapper.providerName || 'mapper').replace(/\s+/g, '_');
    return NextResponse.json({ code, notebook, filename: `${base}_mapsmith.ipynb` });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Generation failed: ${message}` }, { status: 500 });
  }
}
