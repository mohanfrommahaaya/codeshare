import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { listStorageConfigs, saveStorageConfig } from '@/lib/mapsmith/persist';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET() {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const configs = await listStorageConfigs();
  return NextResponse.json({ configs });
}

interface Body {
  name?: string;
  accountName?: string;
  filesystem?: string;
  basePath?: string;
  managedIdentityClientId?: string;
}

/** Create or update an in-app storage destination (managed identity only, no secrets). */
export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const body = (await req.json()) as Body;
    const accountName = body.accountName?.trim();
    if (!accountName) {
      return NextResponse.json({ error: 'Storage account name is required.' }, { status: 400 });
    }
    if (!/^[a-z0-9]{3,24}$/.test(accountName)) {
      return NextResponse.json(
        { error: 'Account name must be 3-24 lowercase letters/digits (the storage account name, not a URL).' },
        { status: 400 }
      );
    }

    const saved = await saveStorageConfig({
      name: body.name,
      accountName,
      filesystem: body.filesystem,
      basePath: body.basePath,
      managedIdentityClientId: body.managedIdentityClientId,
      userEmail: session.user.email,
    });
    return NextResponse.json({ config: saved });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Save failed: ${message}` }, { status: 400 });
  }
}
