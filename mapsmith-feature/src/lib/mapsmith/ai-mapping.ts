/**
 * Mahaaya Mapsmith - intelligent mapping engine (BR-030..BR-033).
 * Uses Azure OpenAI to propose source→target column mappings with confidence and
 * suggested transformations. Falls back to a name/type heuristic if AI is unavailable.
 */
import { getAzureOpenAI, DEPLOYMENT_NAME } from '@/lib/azure-openai';
import { recordUsage } from '@/lib/token-usage';
import type {
  DetectedColumn,
  TargetSchema,
  ColumnMapping,
  Transformation,
  UnmappedSourceColumn,
} from './types';

export interface MappingProposal {
  columnMappings: ColumnMapping[];
  unmappedSourceColumns: UnmappedSourceColumn[];
  usedAi: boolean;
}

// ---------------------------------------------------------------------------
// Heuristic fallback
// ---------------------------------------------------------------------------

function norm(s: string): string {
  return s.toLowerCase().replace(/[^a-z0-9]/g, '');
}

function similarity(a: string, b: string): number {
  const na = norm(a);
  const nb = norm(b);
  if (!na || !nb) return 0;
  if (na === nb) return 1;
  if (na.includes(nb) || nb.includes(na)) return 0.85;
  // token overlap
  const ta = Array.from(new Set(a.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean)));
  const tb = new Set(b.toLowerCase().split(/[^a-z0-9]+/).filter(Boolean));
  const inter = ta.filter((t) => tb.has(t)).length;
  const union = new Set([...ta, ...Array.from(tb)]).size;
  return union ? (inter / union) * 0.8 : 0;
}

function heuristicMapping(columns: DetectedColumn[], target: TargetSchema): MappingProposal {
  const usedSources = new Set<number>();
  const columnMappings: ColumnMapping[] = target.columns.map((tc) => {
    let best: { col: DetectedColumn; score: number } | null = null;
    for (const sc of columns) {
      const score = similarity(tc.name, sc.name);
      if (!best || score > best.score) best = { col: sc, score };
    }
    const matched = best && best.score >= 0.5 ? best.col : null;
    if (matched) usedSources.add(matched.index);
    const transformations: Transformation[] = [{ type: 'trim' }];
    if (matched && (tc.dataType === 'date' || tc.dataType === 'datetime')) {
      transformations.push({ type: 'parseDate', targetFormat: 'yyyy-MM-dd' });
    } else if (matched && (tc.dataType === 'integer' || tc.dataType === 'decimal' || tc.dataType === 'boolean')) {
      transformations.push({ type: 'cast', to: tc.dataType });
    }
    return {
      targetColumn: tc.name,
      targetDataType: tc.dataType,
      required: tc.required,
      sourceColumn: matched ? matched.name : null,
      sourceIndex: matched ? matched.index : null,
      disposition: 'pending',
      confidence: matched ? Math.round((best as { score: number }).score * 100) / 100 : 0,
      transformations: matched ? transformations : [],
      defaultValue: null,
      validationRules: tc.validationRules ?? (tc.required ? [{ type: 'notNull' }] : []),
      rationale: matched ? 'Name/type similarity match.' : 'No confident source match found.',
    };
  });

  const unmappedSourceColumns: UnmappedSourceColumn[] = columns
    .filter((c) => !usedSources.has(c.index))
    .map((c) => ({ sourceColumn: c.name, sourceIndex: c.index, action: 'pending' as const }));

  return { columnMappings, unmappedSourceColumns, usedAi: false };
}

// ---------------------------------------------------------------------------
// AI proposal
// ---------------------------------------------------------------------------

function buildPrompt(columns: DetectedColumn[], target: TargetSchema): string {
  const source = columns.map((c) => ({
    name: c.name,
    index: c.index,
    type: c.inferredType,
    samples: c.sampleValues.slice(0, 3),
  }));
  const tgt = target.columns.map((c) => ({
    name: c.name,
    type: c.dataType,
    required: c.required,
    description: c.description,
  }));
  return `You are a data integration expert. Map SOURCE columns to TARGET columns.

TARGET SCHEMA "${target.name}":
${JSON.stringify(tgt, null, 2)}

SOURCE COLUMNS (detected from the provider file):
${JSON.stringify(source, null, 2)}

For EACH target column, choose the best matching source column (or null if none fits).
Consider column name, data type, and sample values. Suggest transformations needed to
convert the source value to the target type/format. Provide a confidence 0..1 and a short rationale.

Allowed transformation "type" values: trim, upperCase, lowerCase, titleCase, cast, parseDate,
replace, substring, split, concat, lookup, defaultIfEmpty.
- For dates use: {"type":"parseDate","sourceFormat":"MMddyyyy","targetFormat":"yyyy-MM-dd"}
- For numeric/boolean casts use: {"type":"cast","to":"integer|decimal|boolean"}

Respond with STRICT JSON only, no prose, in this exact shape:
{
  "mappings": [
    {
      "targetColumn": "string",
      "sourceColumn": "string|null",
      "confidence": 0.0,
      "transformations": [ { "type": "..." } ],
      "rationale": "short reason"
    }
  ]
}`;
}

interface AiMappingItem {
  targetColumn: string;
  sourceColumn: string | null;
  confidence: number;
  transformations?: Transformation[];
  rationale?: string;
}

function extractJson(text: string): unknown {
  const fenced = text.match(/```(?:json)?\s*([\s\S]*?)```/);
  const raw = fenced ? fenced[1] : text;
  const start = raw.indexOf('{');
  const end = raw.lastIndexOf('}');
  if (start < 0 || end < 0) throw new Error('No JSON object in mapping response.');
  return JSON.parse(raw.slice(start, end + 1));
}

export async function proposeMapping(
  columns: DetectedColumn[],
  target: TargetSchema
): Promise<MappingProposal> {
  if (!process.env.AZURE_OPENAI_ENDPOINT || !process.env.AZURE_OPENAI_API_KEY) {
    return heuristicMapping(columns, target);
  }
  try {
    const client = getAzureOpenAI();
    const completion = await client.chat.completions.create({
      model: DEPLOYMENT_NAME,
      temperature: 0,
      messages: [
        { role: 'system', content: 'You output only valid JSON. No markdown, no commentary.' },
        { role: 'user', content: buildPrompt(columns, target) },
      ],
    });
    await recordUsage('mapsmith', DEPLOYMENT_NAME, completion.usage);
    const content = completion.choices[0]?.message?.content ?? '';
    const parsed = extractJson(content) as { mappings?: AiMappingItem[] };
    const items = parsed.mappings ?? [];
    const byTarget = new Map(items.map((i) => [i.targetColumn, i]));
    const usedSources = new Set<number>();

    const columnMappings: ColumnMapping[] = target.columns.map((tc) => {
      const ai = byTarget.get(tc.name);
      const srcCol = ai?.sourceColumn ?? null;
      const srcMatch = srcCol ? columns.find((c) => c.name === srcCol) ?? null : null;
      if (srcMatch) usedSources.add(srcMatch.index);
      return {
        targetColumn: tc.name,
        targetDataType: tc.dataType,
        required: tc.required,
        sourceColumn: srcMatch ? srcMatch.name : null,
        sourceIndex: srcMatch ? srcMatch.index : null,
        disposition: 'pending',
        confidence: typeof ai?.confidence === 'number' ? Math.max(0, Math.min(1, ai.confidence)) : 0,
        transformations: Array.isArray(ai?.transformations) ? ai!.transformations! : [{ type: 'trim' }],
        defaultValue: null,
        validationRules: tc.validationRules ?? (tc.required ? [{ type: 'notNull' }] : []),
        rationale: ai?.rationale ?? null,
      };
    });

    const unmappedSourceColumns: UnmappedSourceColumn[] = columns
      .filter((c) => !usedSources.has(c.index))
      .map((c) => ({ sourceColumn: c.name, sourceIndex: c.index, action: 'pending' as const }));

    return { columnMappings, unmappedSourceColumns, usedAi: true };
  } catch {
    // Any AI failure → graceful heuristic fallback.
    return heuristicMapping(columns, target);
  }
}
