import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { listTargetSchemas, saveTargetSchema } from '@/lib/mapsmith/persist';
import { parseTargetSchema } from '@/lib/mapsmith/target-schema';
import type { TargetSchema } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';

export async function GET() {
  const session = await getServerSession(authOptions);
  if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
  if (!canUseAccelerators(session.user.email)) {
    return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
  }
  const schemas = await listTargetSchemas();
  return NextResponse.json({ schemas });
}

interface SaveBody {
  schema?: TargetSchema;
  text?: string;
  name?: string;
  version?: string;
  description?: string;
}

/** Save a target schema to the library (from a parsed schema object or raw text). */
export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const body = (await req.json()) as SaveBody;
    let schema: TargetSchema | null = null;
    if (body.schema && Array.isArray(body.schema.columns) && body.schema.columns.length) {
      schema = {
        name: body.name?.trim() || body.schema.name,
        version: body.version?.trim() || body.schema.version,
        columns: body.schema.columns,
      };
    } else if (body.text) {
      schema = parseTargetSchema({ text: body.text, name: body.name, version: body.version });
    }
    if (!schema) {
      return NextResponse.json({ error: 'Provide a schema object or schema text to save.' }, { status: 400 });
    }

    const saved = await saveTargetSchema({
      schema,
      description: body.description,
      userEmail: session.user.email,
    });
    return NextResponse.json({ schema: saved });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Save failed: ${message}` }, { status: 400 });
  }
}
