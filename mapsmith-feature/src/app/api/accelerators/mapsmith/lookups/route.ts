import { NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { listLookups } from '@/lib/mapsmith/persist';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** List stored lookup datasets (names + columns + row counts, no full data). */
export async function GET() {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const lookups = await listLookups();
  return NextResponse.json({ lookups });
}
