import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { parseTargetSchema } from '@/lib/mapsmith/target-schema';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

interface Body {
  text?: string;
  name?: string;
  version?: string;
}

/** Parse a pasted/uploaded target schema and return its structure for preview (BR-020/021). */
export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const body = (await req.json()) as Body;
  if (!body.text || !body.text.trim()) {
    return NextResponse.json({ error: 'Target schema is empty.' }, { status: 400 });
  }
  try {
    const schema = parseTargetSchema({ text: body.text, name: body.name, version: body.version });
    return NextResponse.json({ schema });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: message }, { status: 400 });
  }
}
