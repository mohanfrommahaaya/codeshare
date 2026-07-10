/**
 * Mahaaya Mapsmith - PySpark code generator for Microsoft Fabric.
 *
 * Turns a FileMapperConfig into a self-contained PySpark script that:
 *   1. reads the source file from an Azure Storage path,
 *   2. applies the column mappings + transformations (trim, SSN format, parse date, ...),
 *   3. resolves defaults and casts to target types,
 *   4. optionally splits out validation rejects,
 *   5. writes the conformed output to a target Azure Storage path.
 *
 * Auth is handled by the Fabric workspace, so no secrets are embedded; only paths.
 */
import { activeMappings } from './validate';
import type {
  FileMapperConfig,
  ColumnMapping,
  Transformation,
  MapsmithDataType,
  ValidationRule,
} from './types';

function py(s: string): string {
  return `'${String(s).replace(/\\/g, '\\\\').replace(/'/g, "\\'")}'`;
}

function digitsExpr(e: string): string {
  return `F.regexp_replace(${e}, '[^0-9]', '')`;
}

/** Wrap a Spark column expression with one transformation. */
function applyTransform(e: string, t: Transformation): string {
  switch (t.type) {
    case 'trim':
      return `F.trim(${e})`;
    case 'upperCase':
      return `F.upper(${e})`;
    case 'lowerCase':
      return `F.lower(${e})`;
    case 'titleCase':
      return `F.initcap(${e})`;
    case 'digitsOnly':
      return digitsExpr(e);
    case 'formatSsn': {
      const d = digitsExpr(e);
      const formatted = `F.concat_ws('-', F.substring(${d}, 1, 3), F.substring(${d}, 4, 2), F.substring(${d}, 6, 4))`;
      return `F.when(F.length(${d}) == 9, ${formatted}).otherwise(${e})`;
    }
    case 'cast':
      return t.to ? `(${e}).cast(${py(sparkType(t.to))})` : e;
    case 'parseDate': {
      const src = t.sourceFormat ? `F.to_date(${e}, ${py(t.sourceFormat)})` : `F.to_date(${e})`;
      const tgt = t.targetFormat || 'yyyy-MM-dd';
      return `F.date_format(${src}, ${py(tgt)})`;
    }
    case 'replace': {
      if (t.find == null) return e;
      const pattern = t.useRegex ? t.find : t.find.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
      return `F.regexp_replace(${e}, ${py(pattern)}, ${py(t.replaceWith ?? '')})`;
    }
    case 'substring': {
      const start = (t.start ?? 0) + 1; // Spark substring is 1-based
      const len = t.length ?? 100000;
      return `F.substring(${e}, ${start}, ${len})`;
    }
    case 'split':
      return `F.split(${e}, ${py(t.separator ?? ',')}).getItem(${t.partIndex ?? 0})`;
    case 'concat': {
      const extras = (t.withColumns ?? []).map((c) => `F.col(${py(c)})`).join(', ');
      return `F.concat_ws(${py(t.with ?? '')}, ${e}${extras ? ', ' + extras : ''})`;
    }
    case 'lookup': {
      const entries = Object.entries(t.map ?? {});
      if (entries.length === 0) return e;
      let chain = e;
      for (const [k, v] of entries) {
        chain = `F.when(${e} == ${py(k)}, ${py(v)}).otherwise(${chain})`;
      }
      return chain;
    }
    case 'defaultIfEmpty':
      return `F.when((${e}).isNull() | (F.trim(${e}) == F.lit('')), F.lit(${py(t.value ?? '')})).otherwise(${e})`;
    default:
      return e;
  }
}

function sparkType(t: MapsmithDataType): string {
  switch (t) {
    case 'integer':
      return 'int';
    case 'decimal':
      return 'double';
    case 'boolean':
      return 'boolean';
    case 'date':
      return 'date';
    case 'datetime':
      return 'timestamp';
    default:
      return 'string';
  }
}

/** Pick the Spark source-column reference, honoring headerless files (positional). */
function sourceColRef(m: ColumnMapping, hasHeader: boolean): string | null {
  if (m.sourceColumn == null || m.sourceColumn === '') return null;
  return `F.col(${py(m.sourceColumn)})`;
}

function buildSelectExpr(m: ColumnMapping): string {
  let expr = sourceColRef(m, true) ?? 'F.lit(None)';
  for (const t of m.transformations ?? []) expr = applyTransform(expr, t);
  if (m.defaultValue != null && m.defaultValue !== '') {
    expr = `F.when((${expr}).isNull() | (F.trim((${expr}).cast('string')) == F.lit('')), F.lit(${py(
      m.defaultValue
    )})).otherwise(${expr})`;
  }
  const st = sparkType(m.targetDataType);
  if (st !== 'string') expr = `(${expr}).cast(${py(st)})`;
  return `${expr}.alias(${py(m.targetColumn)})`;
}

function readBlock(mapper: FileMapperConfig): string {
  const s = mapper.source;
  const lines: string[] = [];
  if (s.format === 'excel') {
    lines.push('# Excel via the spark-excel library (add the com.crealytics:spark-excel package to the Fabric env).');
    lines.push('df = (spark.read.format("com.crealytics.spark.excel")');
    lines.push(`    .option("header", ${s.hasHeader ? '"true"' : '"false"'})`);
    lines.push('    .option("inferSchema", "false")');
    lines.push('    .option("treatEmptyValuesAsNulls", "true")');
    if (s.sheetName) lines.push(`    .option("dataAddress", ${py(`'${s.sheetName}'!A1`)})`);
    lines.push('    .load(source_path))');
    if (!s.hasHeader) {
      lines.push("df = df.toDF(*[f'Column{i+1}' for i in range(len(df.columns))])");
    }
    return lines.join('\n');
  }
  if (s.format === 'fixedWidth') {
    lines.push('df_raw = spark.read.text(source_path)');
    const fields = s.fixedWidthLayout ?? [];
    const selects = fields
      .map((f) => `    F.substring('value', ${f.start}, ${f.length}).alias(${py(f.name)})`)
      .join(',\n');
    lines.push('df = df_raw.select(');
    lines.push(selects);
    lines.push(')');
    return lines.join('\n');
  }
  // delimited (csv / tab / txt)
  const sep = s.delimiter === '\t' ? '\\t' : s.delimiter ?? ',';
  lines.push('df = (spark.read');
  lines.push(`    .option('header', ${s.hasHeader ? 'True' : 'False'})`);
  lines.push(`    .option('sep', ${py(sep)})`);
  if (s.textQualifier) lines.push(`    .option('quote', ${py(s.textQualifier)})`);
  if (s.encoding && s.encoding !== 'text-layer') lines.push(`    .option('encoding', ${py(s.encoding)})`);
  lines.push(`    .csv(source_path))`);
  if (!s.hasHeader) {
    lines.push('# Headerless file: name columns positionally to match the mapping (Column1, Column2, ...)');
    lines.push("df = df.toDF(*[f'Column{i+1}' for i in range(len(df.columns))])");
  }
  return lines.join('\n');
}

function writeBlock(format: string): string {
  const fmt = format || 'parquet';
  if (fmt === 'csv') {
    return "(df_out.write.mode('overwrite').option('header', True).csv(target_path))";
  }
  if (fmt === 'json') {
    return "(df_out.write.mode('overwrite').json(target_path))";
  }
  if (fmt === 'delta') {
    return "(df_out.write.mode('overwrite').format('delta').save(target_path))";
  }
  return "(df_out.write.mode('overwrite').parquet(target_path))";
}

function validationBlock(mapper: FileMapperConfig): string {
  const mappings = activeMappings(mapper);
  const checks: string[] = [];
  for (const m of mappings) {
    const col = `F.col(${py(m.targetColumn)})`;
    for (const r of m.validationRules ?? []) {
      const cond = ruleCondition(col, r);
      if (cond) checks.push(cond);
    }
  }
  if (checks.length === 0) {
    return '# No validation rules defined; all rows are treated as valid.\ndf_out = df_mapped';
  }
  const validExpr = checks.map((c) => `(${c})`).join(' & ');
  return [
    '# Validation: split rows that satisfy all target rules from rejects.',
    `_valid = ${validExpr}`,
    'df_out = df_mapped.filter(_valid)',
    'df_rejects = df_mapped.filter(~_valid)',
  ].join('\n');
}

function ruleCondition(col: string, r: ValidationRule): string | null {
  switch (r.type) {
    case 'notNull':
      return `${col}.isNotNull() & (F.trim(${col}.cast('string')) != F.lit(''))`;
    case 'regex':
      return r.pattern ? `(${col}.isNull()) | (${col}.rlike(${py(r.pattern)}))` : null;
    case 'allowedValues':
      return r.values && r.values.length
        ? `(${col}.isNull()) | (${col}.isin(${r.values.map((v) => py(v)).join(', ')}))`
        : null;
    case 'length': {
      const parts: string[] = [];
      if (r.min != null) parts.push(`F.length(${col}) >= ${r.min}`);
      if (r.max != null) parts.push(`F.length(${col}) <= ${r.max}`);
      return parts.length ? `(${col}.isNull()) | (${parts.join(' & ')})` : null;
    }
    case 'range': {
      const parts: string[] = [];
      if (r.min != null) parts.push(`${col} >= ${r.min}`);
      if (r.max != null) parts.push(`${col} <= ${r.max}`);
      return parts.length ? `(${col}.isNull()) | (${parts.join(' & ')})` : null;
    }
    default:
      return null;
  }
}

export interface PySparkOptions {
  sourcePath?: string;
  targetPath?: string;
  format?: string;
  writeRejects?: boolean;
  /** Lookup data keyed by lookup name, for embedding + joining. */
  lookupData?: Record<string, { columns: string[]; rows: string[][] }>;
}

const MAX_LOOKUP_ROWS = 5000;

function pySanitize(name: string): string {
  return name.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'lkp';
}

/** Build a cell that embeds a lookup dataset and left-joins it onto the source. */
function lookupJoinCell(
  join: { lookupName: string; sourceColumn: string; lookupKeyColumn: string },
  data: { columns: string[]; rows: string[][] }
): string {
  const prefix = pySanitize(join.lookupName);
  const aliased = data.columns.map((c) => `${prefix}_${c}`);
  const schema = aliased.map((c) => `${c} string`).join(', ');
  const rows = data.rows.slice(0, MAX_LOOKUP_ROWS);
  const rowLiterals = rows.map((r) => `        [${data.columns.map((_, i) => py(r[i] ?? '')).join(', ')}]`).join(',\n');
  const joinKey = `${prefix}_${join.lookupKeyColumn}`;
  const lines = [
    `# Lookup join: ${join.lookupName}  (source.${join.sourceColumn} = ${join.lookupName}.${join.lookupKeyColumn})`,
  ];
  if (data.rows.length > MAX_LOOKUP_ROWS) {
    lines.push(`# NOTE: lookup truncated to the first ${MAX_LOOKUP_ROWS} rows.`);
  }
  lines.push(`_lkp_${prefix} = spark.createDataFrame([`);
  if (rowLiterals) lines.push(rowLiterals);
  lines.push(`    ], ${py(schema)})`);
  lines.push(`df = df.join(_lkp_${prefix}, df[${py(join.sourceColumn)}] == _lkp_${prefix}[${py(joinKey)}], "left")`);
  return lines.join('\n');
}

/** Build the script as an ordered list of notebook cells (each a code block). */
function buildCells(mapper: FileMapperConfig, opts: PySparkOptions = {}): string[] {
  const mappings = activeMappings(mapper);
  const selects = mappings.map((m) => '    ' + buildSelectExpr(m)).join(',\n');
  const format = opts.format || mapper.output?.format || 'parquet';
  const sourcePath = opts.sourcePath || 'abfss://<container>@<account>.dfs.core.windows.net/<source-path>';
  const targetPath = opts.targetPath || 'abfss://<container>@<account>.dfs.core.windows.net/<target-path>';
  const ignored = (mapper.unmappedSourceColumns ?? []).filter((u) => u.action === 'ignored').map((u) => u.sourceColumn);
  const rejectsWanted = opts.writeRejects !== false;

  const cells: string[] = [];

  cells.push(
    [
      `# ===============================================================`,
      `# Mahaaya Mapsmith - generated PySpark for Microsoft Fabric`,
      `# Provider : ${mapper.providerName}`,
      `# Mapper   : ${mapper.mapperId} (v${mapper.version})`,
      `# Target   : ${mapper.targetSchema.name}${mapper.targetSchema.version ? ' v' + mapper.targetSchema.version : ''}`,
      `# Source   : ${mapper.fileType}`,
      `# Auth/storage access is provided by the Fabric workspace.`,
      `# ===============================================================`,
      '',
      'from pyspark.sql import functions as F',
      '',
      '# --- Parameters (override here or via a Data Factory pipeline) ---',
      `source_path = ${py(sourcePath)}`,
      `target_path = ${py(targetPath)}`,
    ].join('\n')
  );

  cells.push(['# 1) Read source', readBlock(mapper)].join('\n'));

  // 1b) Lookup joins (embedded reference data joined onto the source).
  const lookups = mapper.lookups ?? [];
  if (lookups.length > 0 && opts.lookupData) {
    for (const join of lookups) {
      const data = opts.lookupData[join.lookupName];
      if (data) cells.push(lookupJoinCell(join, data));
    }
  }

  cells.push(
    [
      '# 2) Map source -> target with transformations, defaults and type casts',
      'df_mapped = df.select(',
      selects,
      ')',
    ].join('\n')
  );

  cells.push(['# 3) Validate', validationBlock(mapper)].join('\n'));

  const write = ['# 4) Write conformed output', writeBlock(format)];
  if (rejectsWanted) {
    write.push('');
    write.push('# Write validation rejects alongside the output (if any).');
    write.push('try:');
    write.push('    if df_rejects.limit(1).count() > 0:');
    write.push(`        df_rejects.write.mode('overwrite').parquet(target_path.rstrip('/') + '/_rejects')`);
    write.push('except NameError:');
    write.push('    pass  # no validation rules, no rejects frame');
  }
  if (ignored.length) {
    write.push('');
    write.push(`# Ignored source columns: ${ignored.join(', ')}`);
  }
  cells.push(write.join('\n'));

  return cells;
}

/** Generate a Fabric-ready PySpark script (flat .py text). */
export function generatePySpark(mapper: FileMapperConfig, opts: PySparkOptions = {}): string {
  return buildCells(mapper, opts).join('\n\n') + '\n';
}

/** Split a cell's source into the Jupyter line-array form (each line keeps its newline except the last). */
function toSourceLines(src: string): string[] {
  const lines = src.split('\n');
  return lines.map((l, i) => (i < lines.length - 1 ? l + '\n' : l));
}

/** Generate a Microsoft Fabric notebook (.ipynb JSON) for the mapper. */
export function generateNotebook(mapper: FileMapperConfig, opts: PySparkOptions = {}): string {
  const cells = buildCells(mapper, opts).map((src) => ({
    cell_type: 'code',
    source: toSourceLines(src),
    metadata: {},
    outputs: [],
    execution_count: null,
  }));

  const nb = {
    nbformat: 4,
    nbformat_minor: 5,
    metadata: {
      language_info: { name: 'python' },
      kernelspec: { name: 'synapse_pyspark', display_name: 'Synapse PySpark' },
      microsoft: { language: 'python', language_group: 'synapse_pyspark' },
    },
    cells,
  };
  return JSON.stringify(nb, null, 1);
}
