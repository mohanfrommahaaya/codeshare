/**
 * Mahaaya Mapsmith - conform engine.
 * Applies a FileMapperConfig to parsed source rows to produce conformed target rows,
 * detects structure drift (BR-072), and serializes conformed output.
 */
import { applyTransformations } from './transforms';
import { activeMappings } from './validate';
import { parseFileAsync } from './parser';
import type { FileMapperConfig, ColumnMapping } from './types';
import type { ParsedFile } from './parser';

export interface ConformedData {
  header: string[];
  rows: string[][];
}

function rowToMap(header: string[], row: string[]): Record<string, string> {
  const map: Record<string, string> = {};
  header.forEach((h, i) => {
    map[h] = row[i] ?? '';
  });
  return map;
}

function resolveValue(mapping: ColumnMapping, rowMap: Record<string, string>): string {
  let value = '';
  if (mapping.sourceColumn != null && mapping.sourceColumn in rowMap) {
    value = rowMap[mapping.sourceColumn];
  }
  value = applyTransformations(value, mapping.transformations ?? [], { row: rowMap });
  if (value.trim() === '' && mapping.defaultValue != null) {
    value = mapping.defaultValue;
  }
  return value;
}

/** Conform parsed source rows to the target shape defined by the mapper. */
export function conform(mapper: FileMapperConfig, parsed: ParsedFile): ConformedData {
  const mappings = activeMappings(mapper);
  const header = mappings.map((m) => m.targetColumn);
  const rows = parsed.rows.map((row) => {
    const rowMap = rowToMap(parsed.header, row);
    return mappings.map((m) => resolveValue(m, rowMap));
  });
  return { header, rows };
}

export interface ConformAsyncResult {
  conformed: ConformedData;
  sampledRows: number;
  totalRows: number;
  notes: string[];
}

/** Parse + conform a source buffer. */
export async function conformAsync(
  mapper: FileMapperConfig,
  buffer: Buffer,
  options: { maxRows?: number } = {}
): Promise<ConformAsyncResult> {
  const parsed = await parseFileAsync(buffer, mapper.source, { maxRows: options.maxRows ?? 0 });
  return {
    conformed: conform(mapper, parsed),
    sampledRows: parsed.rows.length,
    totalRows: parsed.totalRows,
    notes: [],
  };
}

export interface DriftResult {
  driftDetected: boolean;
  details: string[];
}

/**
 * Compare an incoming file's detected source columns to those the mapper expects.
 * Flags new/removed/reordered columns rather than silently processing (BR-072).
 */
export function detectDrift(mapper: FileMapperConfig, incomingHeader: string[]): DriftResult {
  const details: string[] = [];
  const expected = new Set<string>();
  for (const m of mapper.columnMappings) {
    if (m.sourceColumn) expected.add(m.sourceColumn);
  }
  for (const u of mapper.unmappedSourceColumns ?? []) expected.add(u.sourceColumn);

  const incoming = new Set(incomingHeader);

  for (const col of Array.from(expected)) {
    if (!incoming.has(col)) details.push(`Expected source column "${col}" is missing from the incoming file.`);
  }
  for (const col of incomingHeader) {
    if (!expected.has(col)) details.push(`Incoming file has a new/unexpected column "${col}".`);
  }

  // Index drift for required mapped columns (position changed) - informational.
  for (const m of mapper.columnMappings) {
    if (m.sourceColumn && m.sourceIndex != null && incomingHeader[m.sourceIndex] !== m.sourceColumn) {
      const actualIdx = incomingHeader.indexOf(m.sourceColumn);
      if (actualIdx >= 0) {
        details.push(
          `Source column "${m.sourceColumn}" moved from index ${m.sourceIndex} to ${actualIdx}.`
        );
      }
    }
  }

  return { driftDetected: details.length > 0, details };
}

/** CSV-escape a single cell. */
function csvCell(v: string): string {
  if (v == null) return '';
  if (/[",\r\n]/.test(v)) return `"${v.replace(/"/g, '""')}"`;
  return v;
}

/** Serialize conformed data as CSV text. */
export function toCsv(data: ConformedData): string {
  const lines = [data.header.map(csvCell).join(',')];
  for (const row of data.rows) lines.push(row.map(csvCell).join(','));
  return lines.join('\r\n');
}

/** Serialize conformed data as a JSON array of records (keyed by target column). */
export function toJson(data: ConformedData): string {
  const records = data.rows.map((row) => {
    const obj: Record<string, string> = {};
    data.header.forEach((h, i) => {
      obj[h] = row[i] ?? '';
    });
    return obj;
  });
  return JSON.stringify(records, null, 2);
}
