/**
 * Mahaaya Mapsmith - Parquet output.
 * Builds a Parquet buffer from conformed rows, typed per the target schema.
 */
import os from 'os';
import path from 'path';
import { promises as fs } from 'fs';
import { activeMappings } from './validate';
import type { FileMapperConfig, MapsmithDataType } from './types';
import type { ConformedData } from './engine';

// eslint-disable-next-line @typescript-eslint/no-var-requires
const parquet = require('@dsnp/parquetjs');

function parquetField(dataType: MapsmithDataType): { type: string; optional: boolean } {
  switch (dataType) {
    case 'integer':
      return { type: 'INT64', optional: true };
    case 'decimal':
      return { type: 'DOUBLE', optional: true };
    case 'boolean':
      return { type: 'BOOLEAN', optional: true };
    default:
      // string / date / datetime stored as ISO/text
      return { type: 'UTF8', optional: true };
  }
}

function convert(value: string, dataType: MapsmithDataType): string | number | boolean | null {
  if (value == null || value.trim() === '') return null;
  switch (dataType) {
    case 'integer': {
      const n = parseInt(value.replace(/[, ]/g, ''), 10);
      return Number.isFinite(n) ? n : null;
    }
    case 'decimal': {
      const n = parseFloat(value.replace(/[, ]/g, ''));
      return Number.isFinite(n) ? n : null;
    }
    case 'boolean':
      if (/^(true|yes|y|1)$/i.test(value)) return true;
      if (/^(false|no|n|0)$/i.test(value)) return false;
      return null;
    default:
      return value;
  }
}

/** Serialize conformed data to a Parquet buffer (via a temp file). */
export async function toParquetBuffer(mapper: FileMapperConfig, conformed: ConformedData): Promise<Buffer> {
  const mappings = activeMappings(mapper);
  if (mappings.length === 0) {
    throw new Error('No target columns to write.');
  }
  const schemaDef: Record<string, { type: string; optional: boolean }> = {};
  for (const m of mappings) schemaDef[m.targetColumn] = parquetField(m.targetDataType);
  const schema = new parquet.ParquetSchema(schemaDef);

  const tmpPath = path.join(os.tmpdir(), `mapsmith-${process.pid}-${Date.now()}.parquet`);
  const writer = await parquet.ParquetWriter.openFile(schema, tmpPath);
  try {
    for (const row of conformed.rows) {
      const obj: Record<string, string | number | boolean | null> = {};
      mappings.forEach((m, i) => {
        obj[m.targetColumn] = convert(row[i] ?? '', m.targetDataType);
      });
      await writer.appendRow(obj);
    }
  } finally {
    await writer.close();
  }
  const buf = await fs.readFile(tmpPath);
  await fs.unlink(tmpPath).catch(() => {});
  return buf;
}
