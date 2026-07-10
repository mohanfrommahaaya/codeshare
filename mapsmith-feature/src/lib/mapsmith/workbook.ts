/**
 * Mahaaya Mapsmith - multi-tab Excel workbook helpers.
 * Converts workbook sheets into target schemas or lookup datasets.
 */
import { inferColumnType } from './detect';
import type { WorkbookSheet } from './parser';
import type { TargetSchema, TargetColumn } from './types';

const TYPE_SAMPLE_ROWS = 50;

/** Infer a target schema (column names + data types) from a sheet. */
export function sheetToTargetSchema(sheet: WorkbookSheet): TargetSchema {
  const columns: TargetColumn[] = sheet.header.map((name, idx) => {
    const colVals = sheet.rows.slice(0, TYPE_SAMPLE_ROWS).map((r) => r[idx] ?? '');
    return { name, dataType: inferColumnType(colVals), required: false };
  });
  return { name: sheet.name, columns };
}

export interface LookupData {
  name: string;
  columns: string[];
  rows: string[][];
  rowCount: number;
}

/** Build a lookup dataset (full data) from a sheet. */
export function sheetToLookup(sheet: WorkbookSheet): LookupData {
  return { name: sheet.name, columns: sheet.header, rows: sheet.rows, rowCount: sheet.rowCount };
}
