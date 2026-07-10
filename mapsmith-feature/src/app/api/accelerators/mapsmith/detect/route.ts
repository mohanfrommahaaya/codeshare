import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { detectStructureAsync, redetectWithStructure } from '@/lib/mapsmith/detect';
import type { MapsmithFileFormat, SourceStructure } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

const MAX_BYTES = 25 * 1024 * 1024;

export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    let form: FormData;
    try {
      form = await req.formData();
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      return NextResponse.json(
        { error: `Upload could not be read: ${message}. The file may exceed the server body-size limit.` },
        { status: 400 }
      );
    }

    const entry = form.get('file');
    if (!entry || typeof entry === 'string' || typeof (entry as { arrayBuffer?: unknown }).arrayBuffer !== 'function') {
      return NextResponse.json({ error: 'No file uploaded. Expected field "file".' }, { status: 400 });
    }
    const file = entry as { name?: string; size?: number; arrayBuffer: () => Promise<ArrayBuffer> };
    const filename = typeof file.name === 'string' ? file.name : 'upload.csv';
    if (typeof file.size === 'number' && file.size > MAX_BYTES) {
      return NextResponse.json({ error: 'File too large (max 25 MB).' }, { status: 413 });
    }

    const buffer = Buffer.from(await file.arrayBuffer());
    // Explicit structure (user adjusted skip rows / header / delimiter / sheet): re-parse with it.
    const structureRaw = form.get('structure');
    if (typeof structureRaw === 'string' && structureRaw.trim()) {
      try {
        const structure = JSON.parse(structureRaw) as SourceStructure;
        return NextResponse.json(redetectWithStructure(buffer, structure));
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        return NextResponse.json({ error: `Re-parse failed: ${message}` }, { status: 400 });
      }
    }

    const formatOverride = (form.get('format') as string | null) || undefined;
    const encodingOverride = (form.get('encoding') as string | null) || undefined;
    const sheetName = (form.get('sheet') as string | null) || undefined;

    const result = await detectStructureAsync({
      buffer,
      filename,
      formatOverride: formatOverride as MapsmithFileFormat | undefined,
      encodingOverride,
      sheetName,
    });

    return NextResponse.json(result);
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Detection failed: ${message}` }, { status: 500 });
  }
}
