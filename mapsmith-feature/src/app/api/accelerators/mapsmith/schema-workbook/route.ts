import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { readExcelWorkbook } from '@/lib/mapsmith/parser';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const MAX_BYTES = 25 * 1024 * 1024;

/** Parse a multi-tab Excel workbook and return a preview of each sheet (for target/lookup flagging). */
export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const form = await req.formData();
    const entry = form.get('file');
    if (!entry || typeof entry === 'string' || typeof (entry as { arrayBuffer?: unknown }).arrayBuffer !== 'function') {
      return NextResponse.json({ error: 'No file uploaded. Expected field "file".' }, { status: 400 });
    }
    const file = entry as { name?: string; size?: number; arrayBuffer: () => Promise<ArrayBuffer> };
    if (typeof file.size === 'number' && file.size > MAX_BYTES) {
      return NextResponse.json({ error: 'File too large (max 25 MB).' }, { status: 413 });
    }

    const buffer = Buffer.from(await file.arrayBuffer());
    const sheets = readExcelWorkbook(buffer).map((s) => ({
      name: s.name,
      columns: s.header,
      sampleRows: s.rows.slice(0, 5),
      rowCount: s.rowCount,
    }));
    const workbook = (file.name || 'workbook').replace(/\.[^.]+$/, '');
    return NextResponse.json({ workbook, sheets });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Could not read workbook: ${message}` }, { status: 500 });
  }
}
