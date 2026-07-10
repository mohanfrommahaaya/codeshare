import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { readExcelWorkbook } from '@/lib/mapsmith/parser';
import { sheetToTargetSchema, sheetToLookup } from '@/lib/mapsmith/workbook';
import { saveTargetSchema, saveLookup } from '@/lib/mapsmith/persist';
import type { TargetSchema } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

type Role = 'target' | 'lookup' | 'ignore';

/**
 * Register sheets from a multi-tab Excel workbook: target sheets become target schemas
 * (one per sheet), lookup sheets are stored as lookup datasets. Returns the target schemas.
 */
export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const form = await req.formData();
    const entry = form.get('file');
    const rolesRaw = form.get('roles');
    const workbook = (form.get('workbook') as string | null) || undefined;
    if (!entry || typeof entry === 'string' || typeof (entry as { arrayBuffer?: unknown }).arrayBuffer !== 'function') {
      return NextResponse.json({ error: 'No file uploaded. Expected field "file".' }, { status: 400 });
    }
    if (typeof rolesRaw !== 'string') {
      return NextResponse.json({ error: 'Missing "roles" map.' }, { status: 400 });
    }
    const roles = JSON.parse(rolesRaw) as Record<string, Role>;

    const buffer = Buffer.from(await (entry as { arrayBuffer: () => Promise<ArrayBuffer> }).arrayBuffer());
    const sheets = readExcelWorkbook(buffer);

    const targetSchemas: TargetSchema[] = [];
    const lookups: { name: string; columns: string[]; rowCount: number }[] = [];

    for (const sheet of sheets) {
      const role = roles[sheet.name] ?? 'ignore';
      if (role === 'target') {
        const schema = sheetToTargetSchema(sheet);
        await saveTargetSchema({ schema, description: workbook ? `From ${workbook}` : undefined, userEmail: session.user.email });
        targetSchemas.push(schema);
      } else if (role === 'lookup') {
        const lk = sheetToLookup(sheet);
        await saveLookup({
          name: lk.name,
          columns: lk.columns,
          rows: lk.rows,
          rowCount: lk.rowCount,
          workbook,
          userEmail: session.user.email,
        });
        lookups.push({ name: lk.name, columns: lk.columns, rowCount: lk.rowCount });
      }
    }

    return NextResponse.json({
      targetSchemas,
      lookups,
      savedSchemaCount: targetSchemas.length,
      savedLookupCount: lookups.length,
    });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Register failed: ${message}` }, { status: 500 });
  }
}
