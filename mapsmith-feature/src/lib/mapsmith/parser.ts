/**
 * Mahaaya Mapsmith - file parsing.
 * Turns a raw uploaded buffer into rows of string cells for a given SourceStructure.
 * Supports delimited (CSV/TXT/tab/custom), fixed-width, and Excel sources.
 */
import iconv from 'iconv-lite';
import * as XLSX from 'xlsx';
import type { SourceStructure, FixedWidthField } from './types';

const SUPPORTED_ENCODINGS = ['utf-8', 'utf-16le', 'utf-16be', 'windows-1252', 'latin1'];

/** Sniff encoding from a BOM; default to utf-8. Caller may override. */
export function detectEncoding(buf: Buffer): string {
  if (buf.length >= 3 && buf[0] === 0xef && buf[1] === 0xbb && buf[2] === 0xbf) return 'utf-8';
  if (buf.length >= 2 && buf[0] === 0xff && buf[1] === 0xfe) return 'utf-16le';
  if (buf.length >= 2 && buf[0] === 0xfe && buf[1] === 0xff) return 'utf-16be';
  return 'utf-8';
}

export function normalizeEncoding(encoding: string): string {
  const lower = encoding.toLowerCase().replace(/_/g, '-');
  if (lower === 'utf8') return 'utf-8';
  if (lower === 'utf16le' || lower === 'utf-16') return 'utf-16le';
  if (lower === 'cp1252' || lower === 'win1252') return 'windows-1252';
  return SUPPORTED_ENCODINGS.includes(lower) ? lower : 'utf-8';
}

export function decodeBuffer(buf: Buffer, encoding: string): string {
  const enc = normalizeEncoding(encoding);
  try {
    return iconv.decode(buf, enc);
  } catch {
    return iconv.decode(buf, 'utf-8');
  }
}

/** Split decoded text into raw lines, tolerant of \r\n, \n, \r. */
export function splitLines(text: string): string[] {
  // Strip a leading BOM if present.
  const clean = text.charCodeAt(0) === 0xfeff ? text.slice(1) : text;
  return clean.split(/\r\n|\r|\n/);
}

/**
 * Parse a single delimited line respecting an optional text qualifier (quote char).
 */
export function parseDelimitedLine(
  line: string,
  delimiter: string,
  qualifier: string | null
): string[] {
  if (!qualifier) {
    return line.split(delimiter);
  }
  const out: string[] = [];
  let cur = '';
  let inQuotes = false;
  for (let i = 0; i < line.length; i++) {
    const ch = line[i];
    if (inQuotes) {
      if (ch === qualifier) {
        if (line[i + 1] === qualifier) {
          cur += qualifier; // escaped quote
          i++;
        } else {
          inQuotes = false;
        }
      } else {
        cur += ch;
      }
    } else if (ch === qualifier) {
      inQuotes = true;
    } else if (ch === delimiter) {
      out.push(cur);
      cur = '';
    } else {
      cur += ch;
    }
  }
  out.push(cur);
  return out;
}

function sliceFixedWidth(line: string, layout: FixedWidthField[]): string[] {
  return layout.map((f) => {
    // start is 1-based
    const begin = Math.max(0, f.start - 1);
    return line.substring(begin, begin + f.length).trim();
  });
}

/** Excel: list sheet names. */
export function listExcelSheets(buf: Buffer): string[] {
  const wb = XLSX.read(buf, { type: 'buffer' });
  return wb.SheetNames;
}

export interface WorkbookSheet {
  name: string;
  header: string[];
  rows: string[][];
  rowCount: number;
}

/** Read every sheet of an Excel workbook as header + data rows (first row treated as header). */
export function readExcelWorkbook(buf: Buffer): WorkbookSheet[] {
  const wb = XLSX.read(buf, { type: 'buffer' });
  return wb.SheetNames.map((name) => {
    const sheet = wb.Sheets[name];
    const matrix = XLSX.utils.sheet_to_json<string[]>(sheet, {
      header: 1,
      raw: false,
      defval: '',
      blankrows: false,
    });
    const cells = matrix.map((r) => (Array.isArray(r) ? r.map((c) => (c == null ? '' : String(c))) : []));
    const headerRow = cells[0] ?? [];
    const header = headerRow.map((h, i) => (h && h.trim() ? h.trim() : `Column${i + 1}`));
    const rows = cells.slice(1);
    return { name, header, rows, rowCount: rows.length };
  });
}

function parseExcel(buf: Buffer, sheetName: string | null): string[][] {
  const wb = XLSX.read(buf, { type: 'buffer' });
  const name = sheetName && wb.SheetNames.includes(sheetName) ? sheetName : wb.SheetNames[0];
  const sheet = wb.Sheets[name];
  const rows = XLSX.utils.sheet_to_json<string[]>(sheet, {
    header: 1,
    raw: false,
    defval: '',
    blankrows: false,
  });
  return rows.map((r) => (Array.isArray(r) ? r.map((c) => (c == null ? '' : String(c))) : []));
}

export interface ParseOptions {
  /** Cap the number of data rows returned (for preview/sampling). 0 = all. */
  maxRows?: number;
}

export interface ParsedFile {
  /** Header names if structure.hasHeader, else generated Column1.. */
  header: string[];
  rows: string[][];
  totalRows: number;
}

/**
 * Parse a buffer into header + data rows according to a confirmed SourceStructure.
 */
export function parseFile(
  buf: Buffer,
  structure: SourceStructure,
  options: ParseOptions = {}
): ParsedFile {
  const maxRows = options.maxRows ?? 0;
  let matrix: string[][];

  if (structure.format === 'excel') {
    matrix = parseExcel(buf, structure.sheetName);
  } else {
    const text = decodeBuffer(buf, structure.encoding);
    let lines = splitLines(text);
    // Drop a single trailing empty line caused by a terminal newline.
    if (lines.length && lines[lines.length - 1] === '') lines = lines.slice(0, -1);

    if (structure.format === 'fixedWidth') {
      const layout = structure.fixedWidthLayout ?? [];
      matrix = lines.map((l) => sliceFixedWidth(l, layout));
    } else {
      const delimiter = structure.delimiter ?? ',';
      matrix = lines.map((l) => parseDelimitedLine(l, delimiter, structure.textQualifier));
    }
  }

  // Apply leading skips (preamble) relative to the top of the matrix.
  const lead = structure.skipLeadingRows ?? 0;
  const trail = structure.skipTrailingRows ?? 0;
  let body = matrix.slice(lead, trail > 0 ? matrix.length - trail : undefined);

  let header: string[];
  if (structure.hasHeader) {
    const headerRow = body[structure.headerRowIndex] ?? body[0] ?? [];
    header = headerRow.map((h, i) => (h && h.trim() ? h.trim() : `Column${i + 1}`));
    body = body.slice((structure.headerRowIndex ?? 0) + 1);
  } else {
    const width = body.reduce((m, r) => Math.max(m, r.length), 0);
    header = Array.from({ length: width }, (_, i) => `Column${i + 1}`);
  }

  const totalRows = body.length;
  const rows = maxRows > 0 ? body.slice(0, maxRows) : body;
  return { header, rows, totalRows };
}

/** Async parse wrapper (kept for callers); delegates to parseFile. */
export async function parseFileAsync(
  buf: Buffer,
  structure: SourceStructure,
  options: ParseOptions = {}
): Promise<ParsedFile> {
  return parseFile(buf, structure, options);
}
