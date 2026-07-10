/**
 * Mahaaya Mapsmith - shared types for the Intelligent File Ingestion & Mapping tool.
 * The FileMapperConfig shape mirrors BRD Appendix A (docs/mahaaya-mapsmith/BRD.md).
 */

export type MapsmithFileFormat =
  | 'csv'
  | 'tab'
  | 'txt'
  | 'fixedWidth'
  | 'excel';

/** Maps to the Prisma MapperFileType enum. */
export type MapperFileTypeEnum =
  | 'CSV'
  | 'TAB_DELIMITED'
  | 'TXT'
  | 'FIXED_WIDTH'
  | 'EXCEL';

export type MapsmithDataType =
  | 'string'
  | 'integer'
  | 'decimal'
  | 'date'
  | 'datetime'
  | 'boolean';

export type Disposition = 'accepted' | 'rejected' | 'corrected' | 'pending';

// ---------------------------------------------------------------------------
// Source structure
// ---------------------------------------------------------------------------

export interface FixedWidthField {
  name: string;
  /** 1-based start position. */
  start: number;
  length: number;
}

export interface SourceStructure {
  format: MapsmithFileFormat;
  encoding: string;
  /** Delimiter for delimited formats (e.g. ",", "\t", "|"). */
  delimiter: string | null;
  textQualifier: string | null;
  hasHeader: boolean;
  headerRowIndex: number;
  skipLeadingRows: number;
  skipTrailingRows: number;
  /** Selected sheet for Excel workbooks. */
  sheetName: string | null;
  /** Layout for fixed-width sources; null otherwise. */
  fixedWidthLayout: FixedWidthField[] | null;
}

export interface DetectedColumn {
  /** Column name (from header, or generated like "Column1"). */
  name: string;
  index: number;
  inferredType: MapsmithDataType;
  sampleValues: string[];
  /** Fixed-width geometry, when applicable. */
  start?: number;
  length?: number;
}

export interface DetectionResult {
  structure: SourceStructure;
  columns: DetectedColumn[];
  /** A handful of raw parsed rows (post structure) for preview. */
  sampleRows: string[][];
  availableSheets?: string[];
  totalSampleRows: number;
  warnings: string[];
}

// ---------------------------------------------------------------------------
// Target schema (user-provided)
// ---------------------------------------------------------------------------

export interface ValidationRule {
  type: 'notNull' | 'regex' | 'allowedValues' | 'length' | 'range';
  pattern?: string;
  values?: string[];
  min?: number;
  max?: number;
}

export interface TargetColumn {
  name: string;
  dataType: MapsmithDataType;
  required: boolean;
  description?: string;
  validationRules?: ValidationRule[];
}

export interface TargetSchema {
  name: string;
  version?: string;
  columns: TargetColumn[];
}

// ---------------------------------------------------------------------------
// Transformations
// ---------------------------------------------------------------------------

export type TransformationType =
  | 'trim'
  | 'upperCase'
  | 'lowerCase'
  | 'titleCase'
  | 'cast'
  | 'parseDate'
  | 'replace'
  | 'substring'
  | 'split'
  | 'concat'
  | 'lookup'
  | 'defaultIfEmpty'
  | 'formatSsn'
  | 'digitsOnly';

export interface Transformation {
  type: TransformationType;
  /** parseDate */
  sourceFormat?: string;
  targetFormat?: string;
  /** cast */
  to?: MapsmithDataType;
  /** replace */
  find?: string;
  replaceWith?: string;
  useRegex?: boolean;
  /** substring */
  start?: number;
  length?: number;
  /** split */
  separator?: string;
  partIndex?: number;
  /** concat - additional source columns to append, joined by `with` */
  withColumns?: string[];
  with?: string;
  /** lookup - value remap */
  map?: Record<string, string>;
  /** defaultIfEmpty */
  value?: string;
}

// ---------------------------------------------------------------------------
// Column mapping + disposition
// ---------------------------------------------------------------------------

export interface ColumnMapping {
  targetColumn: string;
  targetDataType: MapsmithDataType;
  required: boolean;
  sourceColumn: string | null;
  sourceIndex: number | null;
  disposition: Disposition;
  confidence: number;
  transformations: Transformation[];
  defaultValue: string | null;
  validationRules: ValidationRule[];
  reviewedBy?: string | null;
  reviewedDt?: string | null;
  note?: string | null;
  /** Free-text rationale captured by the AI suggestion. */
  rationale?: string | null;
}

export interface UnmappedSourceColumn {
  sourceColumn: string;
  sourceIndex: number;
  action: 'ignored' | 'pending';
}

export interface ValidationPolicy {
  onRowFailure: 'rejectRow' | 'warnAndContinue';
  onFileFailure: 'rejectFile' | 'warnAndContinue';
  maxErrorThresholdPct: number;
}

/** A left join of a stored lookup dataset onto the source, keyed by columns. */
export interface LookupJoin {
  /** Name of the stored lookup dataset (MapperLookup). */
  lookupName: string;
  /** Source column used as the join key. */
  sourceColumn: string;
  /** Lookup column used as the join key. */
  lookupKeyColumn: string;
}

/** Source/target locations for the generated PySpark code (Microsoft Fabric). */
export interface OutputConfig {
  /** Azure Storage path the generated code reads from (abfss://... ). */
  sourcePath?: string;
  /** Azure Storage path the generated code writes to (abfss://... ). */
  targetPath?: string;
  /** Output file format written by the generated code. Defaults to parquet. */
  format?: 'csv' | 'json' | 'parquet' | 'delta';

  // --- Legacy in-app ADLS write fields (kept for backward compatibility) ---
  storageProfile?: string;
  adlsFilesystem?: string;
  adlsPath?: string;
}

// ---------------------------------------------------------------------------
// The serialized mapper (BRD Appendix A)
// ---------------------------------------------------------------------------

export interface FileMapperConfig {
  mapperId: string;
  version: string;
  providerName: string;
  fileType: MapperFileTypeEnum;
  feedIdentifier?: string;
  targetSchema: {
    name: string;
    version?: string;
    columns: TargetColumn[];
  };
  source: SourceStructure;
  columnMappings: ColumnMapping[];
  unmappedSourceColumns: UnmappedSourceColumn[];
  /** Lookup datasets joined onto the source before mapping. */
  lookups?: LookupJoin[];
  validationPolicy: ValidationPolicy;
  /** Per-provider target storage destination for conformed output. */
  output?: OutputConfig;
  audit: {
    createdBy?: string | null;
    createdDt?: string | null;
    approvedBy?: string | null;
    approvedDt?: string | null;
  };
}

// ---------------------------------------------------------------------------
// Validation reporting
// ---------------------------------------------------------------------------

export interface RowError {
  rowIndex: number;
  targetColumn: string;
  rule: string;
  value: string;
  message: string;
}

export interface ValidationReport {
  totalRows: number;
  passedRows: number;
  failedRows: number;
  errorCount: number;
  errorRatePct: number;
  errors: RowError[];
  warnings: string[];
}

// ---------------------------------------------------------------------------
// Processing result
// ---------------------------------------------------------------------------

export interface ProcessResult {
  outputPath: string;
  rowsWritten: number;
  validation: ValidationReport;
  driftDetected: boolean;
  driftDetails?: string[];
}

export const FILE_FORMAT_TO_ENUM: Record<MapsmithFileFormat, MapperFileTypeEnum> = {
  csv: 'CSV',
  tab: 'TAB_DELIMITED',
  txt: 'TXT',
  fixedWidth: 'FIXED_WIDTH',
  excel: 'EXCEL',
};
