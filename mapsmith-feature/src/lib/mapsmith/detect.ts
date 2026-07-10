/**
 * Mahaaya Mapsmith - source structure detection (BR-010..BR-014).
 * Best-effort auto-detection; every decision is overridable by the steward.
 */
import {
  decodeBuffer,
  detectEncoding,
  splitLines,
  parseDelimitedLine,
  listExcelSheets,
  parseFile,
} from './parser';
import type {
  DetectionResult,
  DetectedColumn,
  MapsmithDataType,
  MapsmithFileFormat,
  SourceStructure,
} from './types';

const DELIMITER_CANDIDATES = [
  { name: 'comma', char: ',' },
  { name: 'tab', char: '\t' },
  { name: 'pipe', char: '|' },
  { name: 'semicolon', char: ';' },
];

const SAMPLE_LINES = 200;
const PREVIEW_ROWS = 20;

export function formatFromFilename(filename: string): MapsmithFileFormat | null {
  const ext = filename.toLowerCase().split('.').pop() ?? '';
  if (ext === 'csv') return 'csv';
  if (ext === 'tsv' || ext === 'tab') return 'tab';
  if (ext === 'xlsx' || ext === 'xls' || ext === 'xlsm') return 'excel';
  if (ext === 'txt' || ext === 'dat' || ext === 'prn') return 'txt';
  return null;
}

/** Score a delimiter by consistency of column counts across sample lines. */
function scoreDelimiter(lines: string[], delim: string): { count: number; consistency: number } {
  const counts = lines
    .filter((l) => l.length > 0)
    .slice(0, 50)
    .map((l) => parseDelimitedLine(l, delim, '"').length);
  if (counts.length === 0) return { count: 0, consistency: 0 };
  const freq = new Map<number, number>();
  for (const c of counts) freq.set(c, (freq.get(c) ?? 0) + 1);
  let mode = 0;
  let modeFreq = 0;
  for (const [val, f] of freq) {
    if (f > modeFreq && val > 1) {
      modeFreq = f;
      mode = val;
    }
  }
  return { count: mode, consistency: modeFreq / counts.length };
}

/** Detect the most likely delimiter; null if none looks delimited. */
function detectDelimiter(lines: string[]): string | null {
  let best: { char: string; count: number; consistency: number } | null = null;
  for (const cand of DELIMITER_CANDIDATES) {
    const { count, consistency } = scoreDelimiter(lines, cand.char);
    if (count > 1 && consistency >= 0.6) {
      if (!best || count > best.count || (count === best.count && consistency > best.consistency)) {
        best = { char: cand.char, count, consistency };
      }
    }
  }
  return best?.char ?? null;
}

const INT_RE = /^[+-]?\d+$/;
const DEC_RE = /^[+-]?(\d+\.\d*|\.\d+|\d+)([eE][+-]?\d+)?$/;
const BOOL_RE = /^(true|false|yes|no|y|n|0|1)$/i;
const DATE_RES = [
  /^\d{4}-\d{2}-\d{2}$/,
  /^\d{1,2}\/\d{1,2}\/\d{2,4}$/,
  /^\d{1,2}-[A-Za-z]{3}-\d{2,4}$/,
  /^\d{8}$/,
];
const DATETIME_RE = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/;

function inferCellType(v: string): MapsmithDataType {
  const s = v.trim();
  if (s === '') return 'string';
  if (DATETIME_RE.test(s)) return 'datetime';
  if (DATE_RES.some((re) => re.test(s))) return 'date';
  if (INT_RE.test(s)) return 'integer';
  if (DEC_RE.test(s)) return 'decimal';
  if (BOOL_RE.test(s) && !/^\d+$/.test(s)) return 'boolean';
  return 'string';
}

/** Pick the dominant non-empty type for a column. */
export function inferColumnType(values: string[]): MapsmithDataType {
  const counts: Record<MapsmithDataType, number> = {
    string: 0,
    integer: 0,
    decimal: 0,
    date: 0,
    datetime: 0,
    boolean: 0,
  };
  let nonEmpty = 0;
  for (const v of values) {
    if (v.trim() === '') continue;
    nonEmpty++;
    counts[inferCellType(v)]++;
  }
  if (nonEmpty === 0) return 'string';
  // integer + decimal collapse to decimal if mixed
  if (counts.integer + counts.decimal >= nonEmpty * 0.9) {
    return counts.decimal > 0 ? 'decimal' : 'integer';
  }
  if (counts.datetime >= nonEmpty * 0.8) return 'datetime';
  if (counts.date >= nonEmpty * 0.8) return 'date';
  if (counts.boolean >= nonEmpty * 0.9) return 'boolean';
  return 'string';
}

/** Heuristic: does the first row look like a header (mostly non-numeric, distinct)? */
function looksLikeHeader(firstRow: string[], dataRows: string[][]): boolean {
  if (firstRow.length === 0) return false;
  const numericInFirst = firstRow.filter((c) => INT_RE.test(c.trim()) || DEC_RE.test(c.trim())).length;
  if (numericInFirst > firstRow.length / 2) return false;
  const allNonEmpty = firstRow.every((c) => c.trim() !== '');
  const distinct = new Set(firstRow.map((c) => c.trim().toLowerCase())).size === firstRow.length;
  // If data rows have numeric columns where the header cell is text, that's a strong header signal.
  let typeShift = false;
  if (dataRows.length > 0) {
    for (let i = 0; i < firstRow.length; i++) {
      const headerIsText = inferCellType(firstRow[i]) === 'string';
      const colVals = dataRows.map((r) => r[i] ?? '');
      const dataType = inferColumnType(colVals);
      if (headerIsText && dataType !== 'string') typeShift = true;
    }
  }
  return (allNonEmpty && distinct) || typeShift;
}

/** Infer fixed-width column boundaries from columns of consistent spaces. */
function inferFixedWidthLayout(lines: string[]): { name: string; start: number; length: number }[] {
  const sample = lines.filter((l) => l.trim() !== '').slice(0, 100);
  if (sample.length === 0) return [];
  const width = Math.max(...sample.map((l) => l.length));
  // A position is a "gap" if it is whitespace in (almost) every line.
  const isGap: boolean[] = [];
  for (let p = 0; p < width; p++) {
    let spaceCount = 0;
    for (const l of sample) {
      const ch = p < l.length ? l[p] : ' ';
      if (ch === ' ') spaceCount++;
    }
    isGap.push(spaceCount >= sample.length * 0.95);
  }
  // Fields are runs of non-gap positions.
  const fields: { name: string; start: number; length: number }[] = [];
  let p = 0;
  let idx = 0;
  while (p < width) {
    if (!isGap[p]) {
      const start = p;
      while (p < width && !isGap[p]) p++;
      idx++;
      fields.push({ name: `Column${idx}`, start: start + 1, length: p - start });
    } else {
      p++;
    }
  }
  return fields;
}

export interface DetectInput {
  buffer: Buffer;
  filename: string;
  /** Optional overrides supplied by the steward. */
  formatOverride?: MapsmithFileFormat;
  encodingOverride?: string;
  sheetName?: string;
}

export function detectStructure(input: DetectInput): DetectionResult {
  const { buffer, filename } = input;
  const warnings: string[] = [];
  const fromName = formatFromFilename(filename);
  let format: MapsmithFileFormat = input.formatOverride ?? fromName ?? 'csv';

  // ---- Excel branch ----
  if (format === 'excel') {
    const sheets = listExcelSheets(buffer);
    const sheetName = input.sheetName ?? sheets[0] ?? null;
    const structure: SourceStructure = {
      format: 'excel',
      encoding: 'n/a',
      delimiter: null,
      textQualifier: null,
      hasHeader: true,
      headerRowIndex: 0,
      skipLeadingRows: 0,
      skipTrailingRows: 0,
      sheetName,
      fixedWidthLayout: null,
    };
    const parsed = parseFile(buffer, { ...structure, hasHeader: false }, { maxRows: SAMPLE_LINES });
    const firstRow = parsed.rows[0] ?? [];
    const rest = parsed.rows.slice(1);
    structure.hasHeader = looksLikeHeader(firstRow, rest);
    const finalParsed = parseFile(buffer, structure, { maxRows: SAMPLE_LINES });
    return buildResult(structure, finalParsed.header, finalParsed.rows, finalParsed.totalRows, warnings, sheets);
  }

  // ---- Text branch ----
  const encoding = input.encodingOverride ?? detectEncoding(buffer);
  const text = decodeBuffer(buffer, encoding);
  let lines = splitLines(text).filter((_, i, arr) => !(i === arr.length - 1 && arr[i] === ''));
  const sampleLines = lines.slice(0, SAMPLE_LINES);

  let delimiter = detectDelimiter(sampleLines);
  let fixedWidthLayout: SourceStructure['fixedWidthLayout'] = null;

  if (input.formatOverride === 'fixedWidth' || (!delimiter && format !== 'csv' && format !== 'tab')) {
    // No reliable delimiter → treat as fixed-width.
    format = 'fixedWidth';
    fixedWidthLayout = inferFixedWidthLayout(sampleLines);
    if (fixedWidthLayout.length <= 1) {
      warnings.push('Could not confidently infer fixed-width columns; please adjust boundaries manually.');
    }
  } else {
    if (!delimiter) {
      delimiter = ',';
      warnings.push('Delimiter could not be detected confidently; defaulted to comma. Override if incorrect.');
    }
    if (delimiter === '\t') format = format === 'csv' ? 'tab' : format;
    else if (format === 'fixedWidth') format = 'csv';
  }

  const structure: SourceStructure = {
    format,
    encoding,
    delimiter: format === 'fixedWidth' ? null : delimiter,
    textQualifier: format === 'fixedWidth' ? null : '"',
    hasHeader: true,
    headerRowIndex: 0,
    skipLeadingRows: 0,
    skipTrailingRows: 0,
    sheetName: null,
    fixedWidthLayout,
  };

  // Determine header by parsing without header first.
  const probe = parseFile(buffer, { ...structure, hasHeader: false }, { maxRows: SAMPLE_LINES });
  structure.hasHeader = looksLikeHeader(probe.rows[0] ?? [], probe.rows.slice(1));

  const parsed = parseFile(buffer, structure, { maxRows: SAMPLE_LINES });
  return buildResult(structure, parsed.header, parsed.rows, parsed.totalRows, warnings);
}

/** Async detection wrapper (kept for callers); delegates to detectStructure. */
export async function detectStructureAsync(input: DetectInput): Promise<DetectionResult> {
  return detectStructure(input);
}

/**
 * Re-parse a buffer with an explicit (user-adjusted) structure and rebuild the detection
 * preview (columns + sample rows). Honors hasHeader, skip rows, delimiter, sheet, etc.
 */
export function redetectWithStructure(buffer: Buffer, structure: SourceStructure): DetectionResult {
  const parsed = parseFile(buffer, structure, { maxRows: SAMPLE_LINES });
  const availableSheets = structure.format === 'excel' ? listExcelSheets(buffer) : undefined;
  return buildResult(structure, parsed.header, parsed.rows, parsed.totalRows, [], availableSheets);
}

function buildResult(
  structure: SourceStructure,
  header: string[],
  rows: string[][],
  totalRows: number,
  warnings: string[],
  availableSheets?: string[]
): DetectionResult {
  const columns: DetectedColumn[] = header.map((name, index) => {
    const colVals = rows.map((r) => r[index] ?? '');
    const layout = structure.fixedWidthLayout?.[index];
    return {
      name,
      index,
      inferredType: inferColumnType(colVals),
      sampleValues: colVals.filter((v) => v.trim() !== '').slice(0, 5),
      ...(layout ? { start: layout.start, length: layout.length } : {}),
    };
  });

  return {
    structure,
    columns,
    sampleRows: rows.slice(0, PREVIEW_ROWS),
    totalSampleRows: totalRows,
    warnings,
    ...(availableSheets ? { availableSheets } : {}),
  };
}
