import { NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { listStorageProfilesAsync, isAdlsConfiguredAsync, defaultAuthTypeAsync } from '@/lib/mapsmith/adls';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

/** Returns configured named storage profiles (names + default filesystem only, no secrets). */
export async function GET() {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  return NextResponse.json({
    defaultConfigured: await isAdlsConfiguredAsync(),
    defaultAuthType: await defaultAuthTypeAsync(),
    profiles: await listStorageProfilesAsync(),
  });
}
