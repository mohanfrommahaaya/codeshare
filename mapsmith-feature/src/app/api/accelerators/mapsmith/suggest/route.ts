import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { canUseAccelerators } from '@/lib/ssis-to-adf/access';
import { parseTargetSchema } from '@/lib/mapsmith/target-schema';
import { proposeMapping } from '@/lib/mapsmith/ai-mapping';
import type { DetectedColumn, TargetSchema } from '@/lib/mapsmith/types';

export const runtime = 'nodejs';
export const dynamic = 'force-dynamic';
export const maxDuration = 60;

interface SuggestBody {
  columns: DetectedColumn[];
  targetSchemaText?: string;
  targetSchema?: TargetSchema;
  targetSchemaName?: string;
  targetSchemaVersion?: string;
  /** PDF AI-extraction: build identity mappings instead of source-to-target matching. */
  aiExtraction?: boolean;
}

export async function POST(req: NextRequest) {
  try {
    const session = await getServerSession(authOptions);
    if (!session?.user) return NextResponse.json({ error: 'Not authenticated' }, { status: 401 });
    if (!canUseAccelerators(session.user.email)) {
      return NextResponse.json({ error: 'Forbidden' }, { status: 403 });
    }

    const body = (await req.json()) as SuggestBody;
    if (!body.aiExtraction && (!Array.isArray(body.columns) || body.columns.length === 0)) {
      return NextResponse.json({ error: 'No source columns provided.' }, { status: 400 });
    }

    let target: TargetSchema;
    if (body.targetSchema && Array.isArray(body.targetSchema.columns) && body.targetSchema.columns.length) {
      target = body.targetSchema;
    } else if (body.targetSchemaText) {
      try {
        target = parseTargetSchema({
          text: body.targetSchemaText,
          name: body.targetSchemaName,
          version: body.targetSchemaVersion,
        });
      } catch (err) {
        const message = err instanceof Error ? err.message : String(err);
        return NextResponse.json({ error: message }, { status: 400 });
      }
    } else {
      return NextResponse.json({ error: 'Provide targetSchema or targetSchemaText.' }, { status: 400 });
    }

    // PDF AI extraction: each target column is filled directly by the model, so mappings are identity.
    if (body.aiExtraction) {
      const columnMappings = target.columns.map((tc) => ({
        targetColumn: tc.name,
        targetDataType: tc.dataType,
        required: tc.required,
        sourceColumn: tc.name,
        sourceIndex: null,
        disposition: 'accepted' as const,
        confidence: 1,
        transformations: [],
        defaultValue: null,
        validationRules: tc.validationRules ?? (tc.required ? [{ type: 'notNull' as const }] : []),
        rationale: 'Extracted directly from the document.',
      }));
      return NextResponse.json({
        targetSchema: target,
        columnMappings,
        unmappedSourceColumns: [],
        usedAi: true,
      });
    }

    const proposal = await proposeMapping(body.columns, target);
    return NextResponse.json({ targetSchema: target, ...proposal });
  } catch (err) {
    const message = err instanceof Error ? err.message : String(err);
    return NextResponse.json({ error: `Suggestion failed: ${message}` }, { status: 500 });
  }
}
