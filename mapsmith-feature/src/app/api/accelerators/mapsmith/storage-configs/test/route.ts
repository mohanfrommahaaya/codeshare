import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { testAdlsConnection } from '@/lib/mapsmith/adls';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

interface Body {
  storageProfile?: string;
  accountName?: string;
  filesystem?: string;
  managedIdentityClientId?: string;
}

/** Verify a storage destination: reach the account, ensure the container, confirm write access. */
export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const body = (await req.json()) as Body;
  const result = await testAdlsConnection({
    storageProfile: body.storageProfile,
    accountName: body.accountName?.trim(),
    filesystem: body.filesystem?.trim(),
    managedIdentityClientId: body.managedIdentityClientId?.trim(),
  });
  return NextResponse.json(result);
}
