import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { conformAsync } from '@/lib/mapsmith/engine';
import { validateConformedRows } from '@/lib/mapsmith/validate';
import type { FileMapperConfig } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 90;

const SAMPLE_ROWS = 200;

export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const form = await req.formData();
    const entry = form.get('file');
    const mapperRaw = form.get('mapper');
    if (!entry || typeof entry === 'string' || typeof (entry as { arrayBuffer?: unknown }).arrayBuffer !== 'function') {
      return NextResponse.json({ error: 'No file uploaded. Expected field "file".' }, { status: 400 });
    }
    if (typeof mapperRaw !== 'string') {
      return NextResponse.json({ error: 'Missing "mapper" payload.' }, { status: 400 });
    }

    let mapper: FileMapperConfig;
    try {
      mapper = JSON.parse(mapperRaw) as FileMapperConfig;
    } catch {
      return NextResponse.json({ error: 'Invalid mapper JSON.' }, { status: 400 });
    }

    const file = entry as { arrayBuffer: () => Promise<ArrayBuffer> };
    const buffer = Buffer.from(await file.arrayBuffer());

    const { conformed, sampledRows, totalRows, notes } = await conformAsync(mapper, buffer, {
      maxRows: SAMPLE_ROWS,
    });
    const report = validateConformedRows(mapper, conformed.header, conformed.rows);

    return NextResponse.json({
      report,
      preview: {
        header: conformed.header,
        rows: conformed.rows.slice(0, 20),
      },
      sampledRows,
      totalRows,
      notes,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Validation failed: ${message}` }, { status: 500 });
  }
}
