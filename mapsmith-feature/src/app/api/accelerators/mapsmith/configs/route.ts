import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { listConfigs, saveConfig } from '@/lib/mapsmith/persist';
import { unresolvedRequiredColumns } from '@/lib/mapsmith/assemble';
import type { FileMapperConfig } from '@/lib/mapsmith/types';
import type { MapperFileType, MapperStatus } from '@prisma/client';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

const VALID_FILE_TYPES: MapperFileType[] = ['CSV', 'TAB_DELIMITED', 'TXT', 'FIXED_WIDTH', 'EXCEL'];

export async function GET(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const { searchParams } = new URL(req.url);
  const provider = searchParams.get('provider') || undefined;
  const status = (searchParams.get('status') as MapperStatus | null) || undefined;
  const configs = await listConfigs({ providerName: provider, status });
  return NextResponse.json({ configs });
}

interface SaveBody {
  providerName?: string;
  feedIdentifier?: string;
  targetSchemaName?: string;
  mapper?: FileMapperConfig;
  note?: string;
  activate?: boolean;
}

export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const body = (await req.json()) as SaveBody;
    const providerName = body.providerName?.trim();
    if (!providerName) return NextResponse.json({ error: 'providerName is required.' }, { status: 400 });
    if (!body.mapper) return NextResponse.json({ error: 'mapper is required.' }, { status: 400 });

    const fileType = body.mapper.fileType as MapperFileType;
    if (!VALID_FILE_TYPES.includes(fileType)) {
      return NextResponse.json({ error: `Invalid fileType "${fileType}".` }, { status: 400 });
    }

    // BR-042: block finalize/activate if required target columns are unresolved.
    const unresolved = unresolvedRequiredColumns(body.mapper);
    if (body.activate && unresolved.length > 0) {
      return NextResponse.json(
        { error: `Cannot activate: required target columns unresolved: ${unresolved.join(', ')}` },
        { status: 400 }
      );
    }

    const saved = await saveConfig({
      providerName,
      fileType,
      feedIdentifier: body.feedIdentifier,
      targetSchemaName: body.targetSchemaName ?? body.mapper.targetSchema?.name,
      mapper: body.mapper,
      userEmail: session.user.email,
      note: body.note,
      activate: body.activate,
    });

    return NextResponse.json({ config: saved, unresolved });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Save failed: ${message}` }, { status: 500 });
  }
}
