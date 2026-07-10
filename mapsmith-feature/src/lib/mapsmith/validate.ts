/**
 * Mahaaya Mapsmith - validation & data quality (BR-080..BR-082).
 */
import type {
  FileMapperConfig,
  ValidationReport,
  RowError,
  ValidationRule,
  MapsmithDataType,
  ColumnMapping,
} from './types';

const INT_RE = /^[+-]?\d+$/;
const DEC_RE = /^[+-]?(\d+\.?\d*|\.\d+)([eE][+-]?\d+)?$/;
const DATE_RE = /^\d{4}-\d{2}-\d{2}$/;
const DATETIME_RE = /^\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}/;
const BOOL_RE = /^(true|false)$/i;

function typeMatches(value: string, type: MapsmithDataType): boolean {
  const v = value.trim();
  if (v === '') return true; // emptiness handled by notNull
  switch (type) {
    case 'integer':
      return INT_RE.test(v);
    case 'decimal':
      return DEC_RE.test(v);
    case 'date':
      return DATE_RE.test(v);
    case 'datetime':
      return DATETIME_RE.test(v);
    case 'boolean':
      return BOOL_RE.test(v);
    default:
      return true;
  }
}

function checkRule(value: string, rule: ValidationRule): string | null {
  const v = value ?? '';
  switch (rule.type) {
    case 'notNull':
      return v.trim() === '' ? 'Value is required (notNull).' : null;
    case 'regex':
      if (!rule.pattern || v.trim() === '') return null;
      try {
        return new RegExp(rule.pattern).test(v) ? null : `Value does not match pattern ${rule.pattern}.`;
      } catch {
        return null;
      }
    case 'allowedValues':
      if (!rule.values || v.trim() === '') return null;
      return rule.values.includes(v) ? null : `Value "${v}" not in allowed set.`;
    case 'length': {
      if (v.trim() === '') return null;
      if (rule.max != null && v.length > rule.max) return `Length ${v.length} exceeds max ${rule.max}.`;
      if (rule.min != null && v.length < rule.min) return `Length ${v.length} below min ${rule.min}.`;
      return null;
    }
    case 'range': {
      if (v.trim() === '') return null;
      const n = parseFloat(v);
      if (!Number.isFinite(n)) return null;
      if (rule.max != null && n > rule.max) return `Value ${n} exceeds max ${rule.max}.`;
      if (rule.min != null && n < rule.min) return `Value ${n} below min ${rule.min}.`;
      return null;
    }
    default:
      return null;
  }
}

/** Mappings that produce a target value (not rejected). */
export function activeMappings(mapper: FileMapperConfig): ColumnMapping[] {
  return mapper.columnMappings.filter((m) => m.disposition !== 'rejected');
}

const MAX_REPORTED_ERRORS = 500;

/**
 * Validate already-conformed target rows against the mapper's target rules.
 * `rows` are arrays aligned to `activeMappings(mapper)` target column order.
 */
export function validateConformedRows(
  mapper: FileMapperConfig,
  header: string[],
  rows: string[][]
): ValidationReport {
  const mappings = activeMappings(mapper);
  const colRules: { col: string; idx: number; type: MapsmithDataType; rules: ValidationRule[] }[] =
    mappings.map((m) => ({
      col: m.targetColumn,
      idx: header.indexOf(m.targetColumn),
      type: m.targetDataType,
      rules: m.validationRules ?? [],
    }));

  const errors: RowError[] = [];
  let failedRows = 0;

  rows.forEach((row, rowIndex) => {
    let rowFailed = false;
    for (const c of colRules) {
      if (c.idx < 0) continue;
      const value = row[c.idx] ?? '';
      // type check
      if (!typeMatches(value, c.type)) {
        rowFailed = true;
        if (errors.length < MAX_REPORTED_ERRORS) {
          errors.push({
            rowIndex,
            targetColumn: c.col,
            rule: `type:${c.type}`,
            value,
            message: `Value "${value}" is not a valid ${c.type}.`,
          });
        }
      }
      // explicit rules
      for (const rule of c.rules) {
        const err = checkRule(value, rule);
        if (err) {
          rowFailed = true;
          if (errors.length < MAX_REPORTED_ERRORS) {
            errors.push({ rowIndex, targetColumn: c.col, rule: rule.type, value, message: err });
          }
        }
      }
    }
    if (rowFailed) failedRows++;
  });

  const totalRows = rows.length;
  const warnings: string[] = [];
  if (errors.length >= MAX_REPORTED_ERRORS) {
    warnings.push(`Error list truncated at ${MAX_REPORTED_ERRORS}; more errors exist.`);
  }

  return {
    totalRows,
    passedRows: totalRows - failedRows,
    failedRows,
    errorCount: errors.length,
    errorRatePct: totalRows ? Math.round((failedRows / totalRows) * 10000) / 100 : 0,
    errors,
    warnings,
  };
}
