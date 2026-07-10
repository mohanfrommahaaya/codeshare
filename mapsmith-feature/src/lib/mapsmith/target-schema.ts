/**
 * Mahaaya Mapsmith - parse a user-provided target schema (BR-020/021).
 * Accepts either JSON (a TargetSchema, or an array of columns) or a delimited
 * text table with headers like: name, dataType, required, description.
 */
import type { TargetSchema, TargetColumn, MapsmithDataType, ValidationRule } from './types';

const VALID_TYPES: MapsmithDataType[] = [
  'string',
  'integer',
  'decimal',
  'date',
  'datetime',
  'boolean',
];

function coerceType(raw: unknown): MapsmithDataType {
  const s = String(raw ?? '').trim().toLowerCase();
  if (VALID_TYPES.includes(s as MapsmithDataType)) return s as MapsmithDataType;
  if (['int', 'integer', 'number', 'bigint', 'long'].includes(s)) return 'integer';
  if (['decimal', 'float', 'double', 'numeric', 'money'].includes(s)) return 'decimal';
  if (['datetime', 'timestamp'].includes(s)) return 'datetime';
  if (['date'].includes(s)) return 'date';
  if (['bool', 'boolean', 'bit'].includes(s)) return 'boolean';
  return 'string';
}

function coerceBool(raw: unknown): boolean {
  const s = String(raw ?? '').trim().toLowerCase();
  return s === 'true' || s === 'yes' || s === 'y' || s === '1' || s === 'required';
}

function coerceColumn(obj: Record<string, unknown>): TargetColumn | null {
  const name = String(obj.name ?? obj.column ?? obj.targetColumn ?? '').trim();
  if (!name) return null;
  const rules = Array.isArray(obj.validationRules)
    ? (obj.validationRules as ValidationRule[])
    : undefined;
  const requiredRaw =
    obj.required ??
    obj.mandatory ??
    (obj.nullable === false ? 'true' : obj.nullable === true ? 'false' : undefined);
  return {
    name,
    dataType: coerceType(obj.dataType ?? obj.type ?? obj.datatype),
    required: coerceBool(requiredRaw),
    description: obj.description ? String(obj.description) : undefined,
    ...(rules ? { validationRules: rules } : {}),
  };
}

function parseJsonSchema(text: string): TargetSchema | null {
  let data: unknown;
  try {
    data = JSON.parse(text);
  } catch {
    return null;
  }
  // Array of columns
  if (Array.isArray(data)) {
    const columns = data
      .map((c) => coerceColumn(typeof c === 'string' ? { name: c } : (c as Record<string, unknown>)))
      .filter((c): c is TargetColumn => c !== null);
    return columns.length ? { name: 'TargetSchema', columns } : null;
  }
  // Full schema object
  if (data && typeof data === 'object') {
    const obj = data as Record<string, unknown>;
    const colsRaw = (obj.columns ?? obj.fields) as unknown;
    if (Array.isArray(colsRaw)) {
      const columns = colsRaw
        .map((c) => coerceColumn(typeof c === 'string' ? { name: c } : (c as Record<string, unknown>)))
        .filter((c): c is TargetColumn => c !== null);
      return columns.length
        ? {
            name: String(obj.name ?? 'TargetSchema'),
            version: obj.version ? String(obj.version) : undefined,
            columns,
          }
        : null;
    }
  }
  return null;
}

function parseDelimitedSchema(text: string): TargetSchema | null {
  const lines = text
    .split(/\r\n|\r|\n/)
    .map((l) => l.trim())
    .filter((l) => l.length > 0);
  if (lines.length === 0) return null;

  const delim = lines[0].includes('\t') ? '\t' : lines[0].includes(',') ? ',' : null;

  // Single column of names (one per line, no delimiter)
  if (!delim) {
    const columns = lines.map((name) => ({ name, dataType: 'string' as MapsmithDataType, required: false }));
    return { name: 'TargetSchema', columns };
  }

  const headerCells = lines[0].split(delim).map((c) => c.trim().toLowerCase());
  const hasHeader = headerCells.some((c) => ['name', 'column', 'targetcolumn', 'field'].includes(c));
  const colIndex = (keys: string[]) => headerCells.findIndex((c) => keys.includes(c));

  const nameIdx = hasHeader ? colIndex(['name', 'column', 'targetcolumn', 'field']) : 0;
  const typeIdx = hasHeader ? colIndex(['datatype', 'type']) : 1;
  const reqIdx = hasHeader ? colIndex(['required', 'mandatory', 'nullable']) : 2;
  const descIdx = hasHeader ? colIndex(['description', 'desc']) : -1;

  const dataLines = hasHeader ? lines.slice(1) : lines;
  const columns = dataLines
    .map((line) => {
      const cells = line.split(delim).map((c) => c.trim());
      const name = (cells[nameIdx] ?? '').trim();
      if (!name) return null;
      return {
        name,
        dataType: typeIdx >= 0 ? coerceType(cells[typeIdx]) : ('string' as MapsmithDataType),
        required: reqIdx >= 0 ? coerceBool(cells[reqIdx]) : false,
        description: descIdx >= 0 && cells[descIdx] ? cells[descIdx] : undefined,
      } as TargetColumn;
    })
    .filter((c): c is TargetColumn => c !== null);

  return columns.length ? { name: 'TargetSchema', columns } : null;
}

export interface ParseTargetSchemaInput {
  text: string;
  name?: string;
  version?: string;
}

/** Parse a pasted/uploaded target schema, trying JSON then delimited text. */
export function parseTargetSchema(input: ParseTargetSchemaInput): TargetSchema {
  const trimmed = input.text.trim();
  if (!trimmed) {
    throw new Error('Target schema is empty.');
  }
  const schema = parseJsonSchema(trimmed) ?? parseDelimitedSchema(trimmed);
  if (!schema) {
    throw new Error(
      'Could not parse target schema. Provide JSON (array of columns or {name, columns:[...]}) ' +
        'or a delimited table with a "name" column.'
    );
  }
  // Dedupe by name (last wins) while preserving order.
  const seen = new Map<string, TargetColumn>();
  for (const col of schema.columns) seen.set(col.name, col);
  return {
    name: input.name?.trim() || schema.name || 'TargetSchema',
    version: input.version?.trim() || schema.version,
    columns: Array.from(seen.values()),
  };
}
