/**
 * Mahaaya Mapsmith - assemble a serialized FileMapperConfig (BR-050, Appendix A).
 */
import { FILE_FORMAT_TO_ENUM } from './types';
import type {
  FileMapperConfig,
  SourceStructure,
  TargetSchema,
  ColumnMapping,
  UnmappedSourceColumn,
  ValidationPolicy,
} from './types';

export function generateMapperId(year: number, rand: number): string {
  const seq = String(Math.abs(Math.floor(rand * 9999)) + 1).padStart(4, '0');
  return `MPR-${year}-${seq}`;
}

export const DEFAULT_VALIDATION_POLICY: ValidationPolicy = {
  onRowFailure: 'rejectRow',
  onFileFailure: 'warnAndContinue',
  maxErrorThresholdPct: 5,
};

export interface AssembleInput {
  mapperId?: string;
  version?: string;
  providerName: string;
  feedIdentifier?: string;
  source: SourceStructure;
  targetSchema: TargetSchema;
  columnMappings: ColumnMapping[];
  unmappedSourceColumns: UnmappedSourceColumn[];
  validationPolicy?: ValidationPolicy;
  userEmail?: string | null;
  approvedAt?: string;
}

export function assembleMapper(input: AssembleInput): FileMapperConfig {
  const nowIso = new Date().toISOString();
  return {
    mapperId: input.mapperId ?? generateMapperId(new Date().getFullYear(), Math.random()),
    version: input.version ?? '1.0',
    providerName: input.providerName,
    fileType: FILE_FORMAT_TO_ENUM[input.source.format],
    feedIdentifier: input.feedIdentifier ?? '',
    targetSchema: {
      name: input.targetSchema.name,
      version: input.targetSchema.version,
      columns: input.targetSchema.columns,
    },
    source: input.source,
    columnMappings: input.columnMappings,
    unmappedSourceColumns: input.unmappedSourceColumns,
    validationPolicy: input.validationPolicy ?? DEFAULT_VALIDATION_POLICY,
    audit: {
      createdBy: input.userEmail ?? null,
      createdDt: nowIso,
      approvedBy: input.approvedAt ? input.userEmail ?? null : null,
      approvedDt: input.approvedAt ?? null,
    },
  };
}

/** Required target columns that are neither mapped nor defaulted (blocks finalize - BR-042). */
export function unresolvedRequiredColumns(mapper: FileMapperConfig): string[] {
  return mapper.columnMappings
    .filter(
      (m) =>
        m.required &&
        m.disposition !== 'rejected' &&
        (m.sourceColumn == null || m.sourceColumn === '') &&
        (m.defaultValue == null || m.defaultValue === '')
    )
    .map((m) => m.targetColumn);
}
