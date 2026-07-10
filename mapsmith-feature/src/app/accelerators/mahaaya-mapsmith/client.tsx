'use client';

import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { Textarea } from '@/components/ui/textarea';
import { cn } from '@/lib/utils';
import {
  UploadCloud,
  Loader2,
  AlertTriangle,
  CheckCircle2,
  Download,
  Wand2,
  Database,
  ListChecks,
  RefreshCw,
  Save,
  FileInput,
  FileCode2,
  Trash2,
  Pencil,
  ArrowRight,
  ArrowLeft,
} from 'lucide-react';
import type {
  DetectionResult,
  SourceStructure,
  ColumnMapping,
  UnmappedSourceColumn,
  TargetSchema,
  Disposition,
  FileMapperConfig,
  ValidationReport,
  MapperFileTypeEnum,
  Transformation,
  TransformationType,
  LookupJoin,
} from '@/lib/mapsmith/types';

interface LookupRow {
  id: string;
  name: string;
  columns: string[];
  rowCount: number;
}

/** Must match the generator's pySanitize so aliased lookup columns line up. */
function pySanitize(name: string): string {
  return name.replace(/[^A-Za-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'lkp';
}

// ---------------------------------------------------------------------------
// Helpers
// ---------------------------------------------------------------------------

const FORMAT_TO_ENUM: Record<string, MapperFileTypeEnum> = {
  csv: 'CSV',
  tab: 'TAB_DELIMITED',
  txt: 'TXT',
  fixedWidth: 'FIXED_WIDTH',
  excel: 'EXCEL',
};

const FORMAT_LABELS: Record<string, string> = {
  csv: 'CSV',
  tab: 'Tab-delimited',
  txt: 'Text',
  fixedWidth: 'Fixed-width',
  excel: 'Excel',
};

const TRANSFORM_PRESETS: { type: TransformationType; label: string; make: () => Transformation }[] = [
  { type: 'trim', label: 'Trim whitespace', make: () => ({ type: 'trim' }) },
  { type: 'upperCase', label: 'Uppercase', make: () => ({ type: 'upperCase' }) },
  { type: 'lowerCase', label: 'Lowercase', make: () => ({ type: 'lowerCase' }) },
  { type: 'titleCase', label: 'Title case', make: () => ({ type: 'titleCase' }) },
  { type: 'formatSsn', label: 'Format SSN (9 digits to 123-45-6789)', make: () => ({ type: 'formatSsn' }) },
  { type: 'digitsOnly', label: 'Digits only (strip non-digits)', make: () => ({ type: 'digitsOnly' }) },
  { type: 'parseDate', label: 'Parse date to yyyy-MM-dd', make: () => ({ type: 'parseDate', targetFormat: 'yyyy-MM-dd' }) },
];

/** Reconstruct source columns from a saved mapper (no sample file when editing). */
function deriveSourceColumns(mapper: FileMapperConfig): DetectionResult['columns'] {
  const names = new Map<string, number>();
  for (const m of mapper.columnMappings ?? []) {
    if (m.sourceColumn && !names.has(m.sourceColumn)) {
      names.set(m.sourceColumn, m.sourceIndex ?? names.size);
    }
  }
  for (const u of mapper.unmappedSourceColumns ?? []) {
    if (u.sourceColumn && !names.has(u.sourceColumn)) names.set(u.sourceColumn, u.sourceIndex ?? names.size);
  }
  return Array.from(names.entries()).map(([name, index]) => ({
    name,
    index,
    inferredType: 'string' as const,
    sampleValues: [],
  }));
}

function transformChipLabel(t: Transformation): string {
  if (t.type === 'parseDate') return `date to ${t.targetFormat || 'yyyy-MM-dd'}`;
  if (t.type === 'formatSsn') return 'format SSN';
  if (t.type === 'digitsOnly') return 'digits only';
  return t.type;
}

function confidenceColor(c: number): string {
  if (c >= 0.8) return 'bg-green-100 text-green-800';
  if (c >= 0.5) return 'bg-amber-100 text-amber-800';
  return 'bg-red-100 text-red-700';
}

function buildMapper(args: {
  providerName: string;
  feedIdentifier: string;
  structure: SourceStructure;
  targetSchema: TargetSchema;
  mappings: ColumnMapping[];
  unmapped: UnmappedSourceColumn[];
  lookups: LookupJoin[];
  output: { sourcePath: string; targetPath: string; format: 'csv' | 'json' | 'parquet' | 'delta' };
}): FileMapperConfig {
  return {
    mapperId: `MPR-DRAFT`,
    version: '1.0',
    providerName: args.providerName || 'Unknown Provider',
    fileType: FORMAT_TO_ENUM[args.structure.format] ?? 'CSV',
    feedIdentifier: args.feedIdentifier || '',
    targetSchema: {
      name: args.targetSchema.name,
      version: args.targetSchema.version,
      columns: args.targetSchema.columns,
    },
    source: args.structure,
    columnMappings: args.mappings,
    unmappedSourceColumns: args.unmapped,
    lookups: args.lookups,
    validationPolicy: { onRowFailure: 'rejectRow', onFileFailure: 'warnAndContinue', maxErrorThresholdPct: 5 },
    output: {
      sourcePath: args.output.sourcePath.trim() || undefined,
      targetPath: args.output.targetPath.trim() || undefined,
      format: args.output.format,
    },
    audit: { createdDt: new Date().toISOString() },
  };
}

type Step = 'upload' | 'structure' | 'schema' | 'review' | 'finalize';
type Mode = 'build' | 'registry';

const STEPS: { key: Step; label: string }[] = [
  { key: 'upload', label: 'Upload' },
  { key: 'structure', label: 'Structure' },
  { key: 'schema', label: 'Target Schema' },
  { key: 'review', label: 'Review Mapping' },
  { key: 'finalize', label: 'Validate & Save' },
];

interface SavedSchemaRow {
  id: string;
  name: string;
  version: string;
  description: string | null;
  createdBy: string | null;
  updatedAt: string;
}

interface ConfigRow {
  id: string;
  providerName: string;
  fileType: string;
  feedIdentifier: string;
  targetSchemaName: string | null;
  status: string;
  version: number;
  lastValidationDt: string | null;
  lastProcessDt: string | null;
  updatedAt: string;
}

// ---------------------------------------------------------------------------
// Component
// ---------------------------------------------------------------------------

export function MapsmithClient() {
  const [mode, setMode] = useState<Mode>('build');
  const [editConfig, setEditConfig] = useState<{ id: string; mapper: FileMapperConfig } | null>(null);

  const openEditor = useCallback(async (id: string) => {
    const res = await fetch(`/api/accelerators/mapsmith/configs/${id}`);
    const data = await res.json();
    if (!res.ok) return;
    setEditConfig({ id, mapper: data.config.fileMapperConfig as FileMapperConfig });
    setMode('build');
  }, []);

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-3xl font-bold text-gray-900 flex items-center gap-2">
          <FileInput className="h-7 w-7 text-mahaaya-700" /> Mahaaya Mapsmith
        </h1>
        <p className="text-gray-600 mt-1">
          Intelligent file ingestion &amp; mapping. Detect a source file&apos;s structure, automatically map it to
          your target schema, review every column, and save a reusable mapper.
        </p>
      </div>

      <div className="inline-flex rounded-lg border bg-white p-1">
        <button
          onClick={() => setMode('build')}
          className={cn(
            'px-4 py-1.5 text-sm font-medium rounded-md transition-colors',
            mode === 'build' ? 'bg-mahaaya-600 text-white' : 'text-gray-600 hover:text-gray-900'
          )}
        >
          Build a Mapper
        </button>
        <button
          onClick={() => setMode('registry')}
          className={cn(
            'px-4 py-1.5 text-sm font-medium rounded-md transition-colors',
            mode === 'registry' ? 'bg-mahaaya-600 text-white' : 'text-gray-600 hover:text-gray-900'
          )}
        >
          Saved Configurations
        </button>
      </div>

      {mode === 'build' ? (
        <BuildWizard editConfig={editConfig} onEditConsumed={() => setEditConfig(null)} />
      ) : (
        <RegistryPanel onEdit={openEditor} />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Build wizard
// ---------------------------------------------------------------------------

function BuildWizard({
  editConfig,
  onEditConsumed,
}: {
  editConfig: { id: string; mapper: FileMapperConfig } | null;
  onEditConsumed: () => void;
}) {
  const [step, setStep] = useState<Step>('upload');
  const [editMode, setEditMode] = useState(false);
  const [file, setFile] = useState<File | null>(null);
  const [formatOverride, setFormatOverride] = useState<string>('');
  const [encodingOverride, setEncodingOverride] = useState<string>('');
  const [sheet, setSheet] = useState<string>('');

  const [detection, setDetection] = useState<DetectionResult | null>(null);
  const [structure, setStructure] = useState<SourceStructure | null>(null);

  const [schemaText, setSchemaText] = useState('');
  const [schemaName, setSchemaName] = useState('');
  const [schemaVersion, setSchemaVersion] = useState('');
  const [schemaPreview, setSchemaPreview] = useState<TargetSchema | null>(null);
  const [schemaError, setSchemaError] = useState<string | null>(null);
  const [parsingSchema, setParsingSchema] = useState(false);
  const [targetSchema, setTargetSchema] = useState<TargetSchema | null>(null);
  // Target-schema library
  const [savedSchemas, setSavedSchemas] = useState<SavedSchemaRow[]>([]);
  const [schemaMode, setSchemaMode] = useState<'saved' | 'new' | 'workbook'>('new');
  const [selectedSchemaId, setSelectedSchemaId] = useState('');
  const [selectedSchema, setSelectedSchema] = useState<TargetSchema | null>(null);
  const [saveToLibrary, setSaveToLibrary] = useState(true);
  // Multi-tab Excel workbook
  const [workbookFile, setWorkbookFile] = useState<File | null>(null);
  const [workbookName, setWorkbookName] = useState('');
  const [workbookSheets, setWorkbookSheets] = useState<
    { name: string; columns: string[]; sampleRows: string[][]; rowCount: number }[] | null
  >(null);
  const [sheetRoles, setSheetRoles] = useState<Record<string, 'target' | 'lookup' | 'ignore'>>({});
  const [activeTargetSheet, setActiveTargetSheet] = useState('');
  const [workbookResult, setWorkbookResult] = useState<string | null>(null);
  const [mappings, setMappings] = useState<ColumnMapping[]>([]);
  const [unmapped, setUnmapped] = useState<UnmappedSourceColumn[]>([]);
  const [usedAi, setUsedAi] = useState(false);
  const [lookupJoins, setLookupJoins] = useState<LookupJoin[]>([]);
  const [availableLookups, setAvailableLookups] = useState<LookupRow[]>([]);

  const [providerName, setProviderName] = useState('');
  const [feedIdentifier, setFeedIdentifier] = useState('');
  const [knownProviders, setKnownProviders] = useState<string[]>([]);
  const [sourcePath, setSourcePath] = useState('');
  const [targetPath, setTargetPath] = useState('');
  const [outputFormat, setOutputFormat] = useState<'csv' | 'json' | 'parquet' | 'delta'>('parquet');
  const [generatedCode, setGeneratedCode] = useState<string | null>(null);
  const [generatedNotebook, setGeneratedNotebook] = useState<string | null>(null);
  const [notebookName, setNotebookName] = useState<string>('mapsmith.ipynb');
  const [validation, setValidation] = useState<ValidationReport | null>(null);
  const [preview, setPreview] = useState<{ header: string[]; rows: string[][] } | null>(null);

  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  const stepIndex = STEPS.findIndex((s) => s.key === step);

  // Hydrate the wizard from a saved configuration when the user chooses to edit it.
  useEffect(() => {
    if (!editConfig) return;
    const m = editConfig.mapper;
    setStructure(m.source);
    setTargetSchema(m.targetSchema);
    setSchemaPreview(m.targetSchema);
    setMappings(m.columnMappings ?? []);
    setUnmapped(m.unmappedSourceColumns ?? []);
    setLookupJoins(m.lookups ?? []);
    setProviderName(m.providerName ?? '');
    setFeedIdentifier(m.feedIdentifier ?? '');
    setSourcePath(m.output?.sourcePath ?? '');
    setTargetPath(m.output?.targetPath ?? '');
    setOutputFormat((m.output?.format as 'csv' | 'json' | 'parquet' | 'delta') ?? 'parquet');
    setDetection({
      structure: m.source,
      columns: deriveSourceColumns(m),
      sampleRows: [],
      totalSampleRows: 0,
      warnings: [],
    });
    setUsedAi(false);
    setEditMode(true);
    setStep('review');
    onEditConsumed();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [editConfig]);

  const loadSavedSchemas = useCallback(async () => {
    try {
      const res = await fetch('/api/accelerators/mapsmith/schemas');
      if (!res.ok) return;
      const data = await res.json();
      const list: SavedSchemaRow[] = data.schemas ?? [];
      setSavedSchemas(list);
      // Default to picking an existing schema when the library is not empty.
      if (list.length > 0) setSchemaMode((m) => (m === 'new' && !schemaText ? 'saved' : m));
    } catch {
      /* ignore */
    }
  }, [schemaText]);

  useEffect(() => {
    loadSavedSchemas();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const loadLookups = useCallback(async () => {
    try {
      const res = await fetch('/api/accelerators/mapsmith/lookups');
      if (!res.ok) return;
      const data = await res.json();
      setAvailableLookups(
        (data.lookups ?? []).map((l: { id: string; name: string; columns: string[]; rowCount: number }) => ({
          id: l.id,
          name: l.name,
          columns: l.columns ?? [],
          rowCount: l.rowCount ?? 0,
        }))
      );
    } catch {
      /* ignore */
    }
  }, []);

  useEffect(() => {
    loadLookups();
  }, [loadLookups]);

  // Known provider names from saved configs, for the provider picker on the connection page.
  useEffect(() => {
    (async () => {
      try {
        const res = await fetch('/api/accelerators/mapsmith/configs');
        if (!res.ok) return;
        const data = await res.json();
        const list = (data.configs ?? []) as { providerName: string }[];
        const names: string[] = Array.from(new Set(list.map((c) => c.providerName).filter(Boolean)));
        names.sort();
        setKnownProviders(names);
      } catch {
        /* ignore */
      }
    })();
  }, []);

  const selectSavedSchema = useCallback(async (id: string) => {
    setSelectedSchemaId(id);
    setSelectedSchema(null);
    setSchemaPreview(null);
    setSchemaError(null);
    if (!id) return;
    try {
      const res = await fetch(`/api/accelerators/mapsmith/schemas/${id}`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Could not load schema');
      const s = data.schema;
      const schema: TargetSchema = { name: s.name, version: s.version || undefined, columns: s.columns };
      setSelectedSchema(schema);
      setSchemaPreview(schema);
    } catch (e) {
      setSchemaError(e instanceof Error ? e.message : String(e));
    }
  }, []);

  const detect = useCallback(async () => {
    if (!file) return;
    setBusy(true);
    setError(null);
    try {
      const fd = new FormData();
      fd.append('file', file);
      if (formatOverride) fd.append('format', formatOverride);
      if (encodingOverride) fd.append('encoding', encodingOverride);
      if (sheet) fd.append('sheet', sheet);
      const res = await fetch('/api/accelerators/mapsmith/detect', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Detection failed');
      setDetection(data);
      setStructure(data.structure);
      setStep('structure');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [file, formatOverride, encodingOverride, sheet]);

  // Re-parse the file with a user-adjusted structure so the preview/columns update.
  const reparseSeq = useRef(0);
  const reparse = useCallback(
    async (newStructure: SourceStructure) => {
      if (!file) return;
      const seq = ++reparseSeq.current;
      setBusy(true);
      setError(null);
      try {
        const fd = new FormData();
        fd.append('file', file);
        fd.append('structure', JSON.stringify(newStructure));
        const res = await fetch('/api/accelerators/mapsmith/detect', { method: 'POST', body: fd });
        const data = await res.json();
        if (seq !== reparseSeq.current) return; // a newer change superseded this one
        if (!res.ok) throw new Error(data.error || 'Re-parse failed');
        setDetection(data);
        setStructure(data.structure);
      } catch (e) {
        if (seq === reparseSeq.current) setError(e instanceof Error ? e.message : String(e));
      } finally {
        if (seq === reparseSeq.current) setBusy(false);
      }
    },
    [file]
  );

  const suggest = useCallback(async () => {
    if (!detection) return;
    const usingSaved = schemaMode !== 'new' && !!selectedSchema;
    if (!usingSaved && !schemaText.trim()) {
      setError('Provide a target schema (pick a saved one, add a new one, or register a workbook target).');
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/accelerators/mapsmith/suggest', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          columns: detection.columns,
          ...(usingSaved
            ? { targetSchema: selectedSchema }
            : {
                targetSchemaText: schemaText,
                targetSchemaName: schemaName || undefined,
                targetSchemaVersion: schemaVersion || undefined,
              }),
        }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Suggestion failed');
      setTargetSchema(data.targetSchema);
      setMappings(data.columnMappings);
      setUnmapped(data.unmappedSourceColumns);
      setUsedAi(data.usedAi);

      // Save a newly entered schema to the library for reuse next time.
      if (!usingSaved && saveToLibrary && data.targetSchema) {
        try {
          await fetch('/api/accelerators/mapsmith/schemas', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ schema: data.targetSchema }),
          });
          loadSavedSchemas();
        } catch {
          /* non-fatal: continue even if saving to the library fails */
        }
      }
      setStep('review');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [detection, schemaText, schemaName, schemaVersion, schemaMode, selectedSchema, saveToLibrary, loadSavedSchemas]);

  const previewSchema = useCallback(
    async (text: string, name: string, version: string) => {
      if (!text.trim()) {
        setSchemaPreview(null);
        setSchemaError(null);
        return;
      }
      setParsingSchema(true);
      setSchemaError(null);
      try {
        const res = await fetch('/api/accelerators/mapsmith/parse-schema', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, name: name || undefined, version: version || undefined }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Could not parse schema');
        setSchemaPreview(data.schema);
      } catch (e) {
        setSchemaPreview(null);
        setSchemaError(e instanceof Error ? e.message : String(e));
      } finally {
        setParsingSchema(false);
      }
    },
    []
  );

  const onSchemaFile = useCallback(
    async (f: File | null) => {
      if (!f) return;
      const text = await f.text();
      setSchemaText(text);
      // Default the schema name to the file name (without extension) if not already set.
      const nm = schemaName || f.name.replace(/\.[^.]+$/, '');
      setSchemaName(nm);
      await previewSchema(text, nm, schemaVersion);
    },
    [previewSchema, schemaName, schemaVersion]
  );

  const onWorkbookFile = useCallback(async (f: File | null) => {
    if (!f) return;
    setWorkbookFile(f);
    setWorkbookSheets(null);
    setWorkbookResult(null);
    setSchemaError(null);
    setParsingSchema(true);
    try {
      const fd = new FormData();
      fd.append('file', f);
      const res = await fetch('/api/accelerators/mapsmith/schema-workbook', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Could not read workbook');
      setWorkbookName(data.workbook ?? f.name.replace(/\.[^.]+$/, ''));
      setWorkbookSheets(data.sheets);
      // Default every sheet to "ignore"; the user flags target/lookup.
      const roles: Record<string, 'target' | 'lookup' | 'ignore'> = {};
      (data.sheets ?? []).forEach((s: { name: string }) => (roles[s.name] = 'ignore'));
      setSheetRoles(roles);
      setActiveTargetSheet('');
    } catch (e) {
      setSchemaError(e instanceof Error ? e.message : String(e));
    } finally {
      setParsingSchema(false);
    }
  }, []);

  const registerWorkbook = useCallback(async () => {
    if (!workbookFile) return;
    const targets = Object.entries(sheetRoles)
      .filter(([, r]) => r === 'target')
      .map(([n]) => n);
    if (targets.length === 0) {
      setSchemaError('Flag at least one sheet as Target data.');
      return;
    }
    const useTarget = activeTargetSheet || targets[0];
    setParsingSchema(true);
    setSchemaError(null);
    try {
      const fd = new FormData();
      fd.append('file', workbookFile);
      fd.append('roles', JSON.stringify(sheetRoles));
      fd.append('workbook', workbookName);
      const res = await fetch('/api/accelerators/mapsmith/schema-workbook/register', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Register failed');
      const chosen = (data.targetSchemas ?? []).find((s: TargetSchema) => s.name === useTarget) ?? data.targetSchemas?.[0];
      if (chosen) {
        setSelectedSchema(chosen);
        setSchemaPreview(chosen);
      }
      setWorkbookResult(
        `Registered ${data.savedSchemaCount} target schema(s) and ${data.savedLookupCount} lookup(s). ` +
          (chosen ? `Using "${chosen.name}" as the target.` : '')
      );
      loadSavedSchemas();
    } catch (e) {
      setSchemaError(e instanceof Error ? e.message : String(e));
    } finally {
      setParsingSchema(false);
    }
  }, [workbookFile, sheetRoles, activeTargetSheet, workbookName, loadSavedSchemas]);

  // Columns made available by lookup joins, aliased to match the generated code.
  const lookupColumns = useMemo(() => {
    const out: { value: string; label: string }[] = [];
    for (const j of lookupJoins) {
      const lk = availableLookups.find((l) => l.name === j.lookupName);
      if (!lk) continue;
      const prefix = pySanitize(j.lookupName);
      for (const c of lk.columns) out.push({ value: `${prefix}_${c}`, label: `${j.lookupName}.${c}` });
    }
    return out;
  }, [lookupJoins, availableLookups]);

  const unresolvedRequired = useMemo(
    () =>
      mappings
        .filter(
          (m) =>
            m.required &&
            m.disposition !== 'rejected' &&
            (!m.sourceColumn || m.sourceColumn === '') &&
            (!m.defaultValue || m.defaultValue === '')
        )
        .map((m) => m.targetColumn),
    [mappings]
  );

  const runValidate = useCallback(async () => {
    if (!file || !structure || !targetSchema) return;
    setBusy(true);
    setError(null);
    try {
      const mapper = buildMapper({
        providerName,
        feedIdentifier,
        structure,
        targetSchema,
        mappings,
        unmapped,
        lookups: lookupJoins,
        output: { sourcePath, targetPath, format: outputFormat },
      });
      const fd = new FormData();
      fd.append('file', file);
      fd.append('mapper', JSON.stringify(mapper));
      const res = await fetch('/api/accelerators/mapsmith/validate', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Validation failed');
      setValidation(data.report);
      setPreview(data.preview);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [file, structure, targetSchema, mappings, unmapped, providerName, feedIdentifier, sourcePath, targetPath, outputFormat, lookupJoins]);

  const save = useCallback(
    async (activate: boolean) => {
      if (!structure || !targetSchema) return;
      if (!providerName.trim()) {
        setError('Provider name is required to save.');
        return;
      }
      if (activate && unresolvedRequired.length > 0) {
        setError(`Resolve required columns before activating: ${unresolvedRequired.join(', ')}`);
        return;
      }
      setBusy(true);
      setError(null);
      try {
        const mapper = buildMapper({
          providerName,
          feedIdentifier,
          structure,
          targetSchema,
          mappings,
          unmapped,
          lookups: lookupJoins,
          output: { sourcePath, targetPath, format: outputFormat },
        });
        const res = await fetch('/api/accelerators/mapsmith/configs', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ providerName, feedIdentifier, mapper, activate }),
        });
        const data = await res.json();
        if (!res.ok) throw new Error(data.error || 'Save failed');
        setSaved(
          `Saved configuration for "${data.config.providerName}" (v${data.config.version}, ${data.config.status}).`
        );
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      } finally {
        setBusy(false);
      }
    },
    [structure, targetSchema, mappings, unmapped, providerName, feedIdentifier, unresolvedRequired, sourcePath, targetPath, outputFormat, lookupJoins]
  );

  const downloadMapper = useCallback(() => {
    if (!structure || !targetSchema) return;
    const mapper = buildMapper({
      providerName,
      feedIdentifier,
      structure,
      targetSchema,
      mappings,
      unmapped,
      lookups: lookupJoins,
      output: { sourcePath, targetPath, format: outputFormat },
    });
    const blob = new Blob([JSON.stringify(mapper, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${(providerName || 'mapper').replace(/\s+/g, '_')}_filemapperconfig.json`;
    a.click();
    URL.revokeObjectURL(url);
  }, [structure, targetSchema, mappings, unmapped, providerName, feedIdentifier, sourcePath, targetPath, outputFormat, lookupJoins]);

  const generate = useCallback(async () => {
    if (!structure || !targetSchema) return;
    setBusy(true);
    setError(null);
    try {
      const mapper = buildMapper({
        providerName,
        feedIdentifier,
        structure,
        targetSchema,
        mappings,
        unmapped,
        lookups: lookupJoins,
        output: { sourcePath, targetPath, format: outputFormat },
      });
      const res = await fetch('/api/accelerators/mapsmith/generate-pyspark', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mapper, sourcePath, targetPath, format: outputFormat }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Generation failed');
      setGeneratedCode(data.code);
      setGeneratedNotebook(data.notebook ?? null);
      setNotebookName(data.filename ?? 'mapsmith.ipynb');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [structure, targetSchema, mappings, unmapped, providerName, feedIdentifier, sourcePath, targetPath, outputFormat, lookupJoins]);

  const downloadCode = useCallback(() => {
    if (!generatedNotebook) return;
    const blob = new Blob([generatedNotebook], { type: 'application/x-ipynb+json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = notebookName;
    a.click();
    URL.revokeObjectURL(url);
  }, [generatedNotebook, notebookName]);

  return (
    <div className="space-y-5">
      <Stepper current={stepIndex} />

      {error && <Banner kind="error">{error}</Banner>}

      {step === 'upload' && (
        <Card>
          <CardHeader>
            <CardTitle>Upload a sample source file</CardTitle>
            <CardDescription>
              CSV, TXT, tab-delimited, fixed-width, or Excel. We&apos;ll auto-detect the structure (you can override).
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-4">
            <label className="flex flex-col items-center justify-center gap-2 border-2 border-dashed rounded-xl p-8 cursor-pointer hover:bg-gray-50">
              <UploadCloud className="h-8 w-8 text-mahaaya-600" />
              <span className="text-sm text-gray-700">
                {file ? file.name : 'Click to choose a file'}
              </span>
              <input
                type="file"
                className="hidden"
                accept=".csv,.txt,.tsv,.tab,.dat,.prn,.xls,.xlsx,.xlsm"
                onChange={(e) => setFile(e.target.files?.[0] ?? null)}
              />
            </label>

            <div className="grid gap-3 sm:grid-cols-3">
              <div>
                <Label>Format (optional)</Label>
                <select
                  className="mt-1 w-full border rounded-md h-9 px-2 text-sm"
                  value={formatOverride}
                  onChange={(e) => setFormatOverride(e.target.value)}
                >
                  <option value="">Auto-detect</option>
                  {Object.entries(FORMAT_LABELS).map(([k, v]) => (
                    <option key={k} value={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </div>
              <div>
                <Label>Encoding (optional)</Label>
                <select
                  className="mt-1 w-full border rounded-md h-9 px-2 text-sm"
                  value={encodingOverride}
                  onChange={(e) => setEncodingOverride(e.target.value)}
                >
                  <option value="">Auto-detect</option>
                  <option value="utf-8">UTF-8</option>
                  <option value="utf-16le">UTF-16 LE</option>
                  <option value="windows-1252">Windows-1252</option>
                  <option value="latin1">Latin-1</option>
                </select>
              </div>
              <div>
                <Label>Excel sheet (optional)</Label>
                <Input value={sheet} onChange={(e) => setSheet(e.target.value)} placeholder="Sheet name" className="mt-1" />
              </div>
            </div>
            <div className="flex justify-end">
              <Button onClick={detect} disabled={!file || busy}>
                {busy ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Wand2 className="h-4 w-4 mr-2" />}
                Detect structure
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {step === 'structure' && detection && structure && (
        <StructureStep
          detection={detection}
          structure={structure}
          setStructure={setStructure}
          onReparse={reparse}
          onReDetect={detect}
          onBack={() => setStep(editMode ? 'review' : 'upload')}
          onNext={() => setStep(editMode ? 'review' : 'schema')}
          busy={busy}
        />
      )}

      {step === 'schema' && (
        <Card>
          <CardHeader>
            <CardTitle>Provide the target schema</CardTitle>
            <CardDescription>
              Upload a <code>.json</code> file or paste JSON (array of columns, or {`{ name, columns: [...] }`}), or a
              delimited table with a <code>name</code> column (optional <code>dataType</code>, <code>required</code>,{' '}
              <code>description</code>). Preview the parsed structure before continuing.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="inline-flex flex-wrap rounded-lg border bg-white p-1">
              {savedSchemas.length > 0 && (
                <button
                  onClick={() => {
                    setSchemaMode('saved');
                    setSchemaError(null);
                  }}
                  className={cn(
                    'px-3 py-1.5 text-sm font-medium rounded-md transition-colors',
                    schemaMode === 'saved' ? 'bg-mahaaya-600 text-white' : 'text-gray-600 hover:text-gray-900'
                  )}
                >
                  Use a saved schema ({savedSchemas.length})
                </button>
              )}
              <button
                onClick={() => {
                  setSchemaMode('new');
                  setSelectedSchemaId('');
                  setSelectedSchema(null);
                  setSchemaPreview(null);
                  setSchemaError(null);
                }}
                className={cn(
                  'px-3 py-1.5 text-sm font-medium rounded-md transition-colors',
                  schemaMode === 'new' ? 'bg-mahaaya-600 text-white' : 'text-gray-600 hover:text-gray-900'
                )}
              >
                Add a new schema
              </button>
              <button
                onClick={() => {
                  setSchemaMode('workbook');
                  setSchemaError(null);
                }}
                className={cn(
                  'px-3 py-1.5 text-sm font-medium rounded-md transition-colors',
                  schemaMode === 'workbook' ? 'bg-mahaaya-600 text-white' : 'text-gray-600 hover:text-gray-900'
                )}
              >
                Multi-tab Excel
              </button>
            </div>

            {schemaMode === 'workbook' && (
              <div className="space-y-3">
                <p className="text-xs text-gray-500">
                  Upload a multi-tab Excel workbook. Flag each sheet as <strong>Target data</strong> or{' '}
                  <strong>Lookup</strong>. Each target sheet becomes a target schema; lookup sheets are stored for joins.
                </p>
                <label className="flex flex-col items-center justify-center gap-2 border-2 border-dashed rounded-xl p-5 cursor-pointer hover:bg-gray-50">
                  <UploadCloud className="h-6 w-6 text-mahaaya-600" />
                  <span className="text-sm text-gray-700">{workbookFile ? workbookFile.name : 'Upload a .xlsx workbook'}</span>
                  <input
                    type="file"
                    className="hidden"
                    accept=".xls,.xlsx,.xlsm"
                    onChange={(e) => onWorkbookFile(e.target.files?.[0] ?? null)}
                  />
                </label>

                {workbookSheets && (
                  <div className="space-y-2">
                    <div className="overflow-x-auto border rounded-lg">
                      <table className="w-full text-sm">
                        <thead className="bg-gray-50">
                          <tr>
                            <th className="text-left px-3 py-2">Sheet</th>
                            <th className="text-left px-3 py-2">Columns</th>
                            <th className="text-left px-3 py-2">Rows</th>
                            <th className="text-left px-3 py-2">Role</th>
                            <th className="text-left px-3 py-2">Use as target</th>
                          </tr>
                        </thead>
                        <tbody>
                          {workbookSheets.map((s) => (
                            <tr key={s.name} className="border-t align-top">
                              <td className="px-3 py-2 font-medium">{s.name}</td>
                              <td className="px-3 py-2 text-xs text-gray-500 max-w-xs truncate">
                                {s.columns.join(', ')}
                              </td>
                              <td className="px-3 py-2 text-gray-500">{s.rowCount}</td>
                              <td className="px-3 py-2">
                                <select
                                  className="border rounded h-7 px-1 text-xs"
                                  value={sheetRoles[s.name] ?? 'ignore'}
                                  onChange={(e) =>
                                    setSheetRoles((prev) => ({
                                      ...prev,
                                      [s.name]: e.target.value as 'target' | 'lookup' | 'ignore',
                                    }))
                                  }
                                >
                                  <option value="ignore">Ignore</option>
                                  <option value="target">Target data</option>
                                  <option value="lookup">Lookup</option>
                                </select>
                              </td>
                              <td className="px-3 py-2">
                                {sheetRoles[s.name] === 'target' && (
                                  <input
                                    type="radio"
                                    name="active-target-sheet"
                                    checked={activeTargetSheet === s.name}
                                    onChange={() => setActiveTargetSheet(s.name)}
                                  />
                                )}
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div className="flex items-center gap-2">
                      <Button size="sm" onClick={registerWorkbook} disabled={parsingSchema}>
                        {parsingSchema ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Save className="h-4 w-4 mr-2" />}
                        Register &amp; use selected target
                      </Button>
                      {workbookResult && <span className="text-xs text-green-700">{workbookResult}</span>}
                    </div>
                  </div>
                )}
              </div>
            )}

            {schemaMode === 'saved' && savedSchemas.length > 0 && (
              <div className="space-y-2">
                <Label>Saved target schemas</Label>
                <select
                  className="w-full border rounded-md h-9 px-2 text-sm"
                  value={selectedSchemaId}
                  onChange={(e) => selectSavedSchema(e.target.value)}
                >
                  <option value="">Select a schema...</option>
                  {savedSchemas.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                      {s.version ? ` (v${s.version})` : ''}
                    </option>
                  ))}
                </select>
                <p className="text-xs text-gray-500">
                  Pick a schema you have used before, or switch to &quot;Add a new schema&quot; to upload a different one.
                </p>
              </div>
            )}

            {schemaMode === 'new' && (
              <>
                <label className="flex flex-col items-center justify-center gap-2 border-2 border-dashed rounded-xl p-5 cursor-pointer hover:bg-gray-50">
                  <UploadCloud className="h-6 w-6 text-mahaaya-600" />
                  <span className="text-sm text-gray-700">Upload a target schema (.json) or paste it below</span>
                  <input
                    type="file"
                    className="hidden"
                    accept=".json,.csv,.txt,.tsv"
                    onChange={(e) => onSchemaFile(e.target.files?.[0] ?? null)}
                  />
                </label>

                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <Label>Schema name</Label>
                    <Input value={schemaName} onChange={(e) => setSchemaName(e.target.value)} placeholder="MahaayaCustomer" className="mt-1" />
                  </div>
                  <div>
                    <Label>Schema version (optional)</Label>
                    <Input value={schemaVersion} onChange={(e) => setSchemaVersion(e.target.value)} placeholder="2.0" className="mt-1" />
                  </div>
                </div>
                <Textarea
                  value={schemaText}
                  onChange={(e) => {
                    setSchemaText(e.target.value);
                    setSchemaPreview(null);
                  }}
                  rows={10}
                  placeholder={'[\n  { "name": "CustomerID", "dataType": "string", "required": true },\n  { "name": "OrderDate", "dataType": "date", "required": true }\n]\n\nor a delimited table:\nname,dataType,required\nCustomerID,string,true'}
                  className="font-mono text-xs"
                />

                <div className="flex items-center gap-2 flex-wrap">
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => previewSchema(schemaText, schemaName, schemaVersion)}
                    disabled={!schemaText.trim() || parsingSchema}
                  >
                    {parsingSchema ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <ListChecks className="h-4 w-4 mr-2" />}
                    Preview structure
                  </Button>
                  {schemaPreview && (
                    <span className="text-xs text-gray-500">
                      {schemaPreview.columns.length} columns parsed
                      {schemaPreview.columns.filter((c) => c.required).length > 0
                        ? `, ${schemaPreview.columns.filter((c) => c.required).length} required`
                        : ''}
                    </span>
                  )}
                  <label className="ml-auto flex items-center gap-2 text-sm text-gray-700">
                    <input
                      type="checkbox"
                      checked={saveToLibrary}
                      onChange={(e) => setSaveToLibrary(e.target.checked)}
                    />
                    Save to library for reuse
                  </label>
                </div>
              </>
            )}

            {schemaError && <Banner kind="error">{schemaError}</Banner>}

            {schemaPreview && schemaPreview.columns.length > 0 && (
              <div className="overflow-x-auto border rounded-lg">
                <table className="w-full text-sm">
                  <thead className="bg-gray-50">
                    <tr>
                      <th className="text-left px-3 py-2">Target column</th>
                      <th className="text-left px-3 py-2">Type</th>
                      <th className="text-left px-3 py-2">Required</th>
                      <th className="text-left px-3 py-2">Description</th>
                    </tr>
                  </thead>
                  <tbody>
                    {schemaPreview.columns.map((c) => (
                      <tr key={c.name} className="border-t">
                        <td className="px-3 py-1.5 font-medium">{c.name}</td>
                        <td className="px-3 py-1.5">
                          <Badge variant="secondary">{c.dataType}</Badge>
                        </td>
                        <td className="px-3 py-1.5">
                          {c.required ? <span className="text-red-600">required</span> : <span className="text-gray-400">optional</span>}
                        </td>
                        <td className="px-3 py-1.5 text-gray-600">{c.description ?? ''}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}

            <div className="flex justify-between">
              <Button variant="outline" onClick={() => setStep('structure')}>
                <ArrowLeft className="h-4 w-4 mr-2" /> Back
              </Button>
              <Button
                onClick={suggest}
                disabled={busy || (schemaMode === 'new' ? !schemaText.trim() : !selectedSchema)}
              >
                {busy ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <Wand2 className="h-4 w-4 mr-2" />}
                Detect/Suggest Mapping
              </Button>
            </div>
          </CardContent>
        </Card>
      )}

      {step === 'review' && targetSchema && detection && (
        <ReviewStep
          usedAi={usedAi}
          sourceColumns={detection.columns.map((c) => c.name)}
          lookupColumns={lookupColumns}
          lookupJoins={lookupJoins}
          setLookupJoins={setLookupJoins}
          availableLookups={availableLookups}
          mappings={mappings}
          setMappings={setMappings}
          unmapped={unmapped}
          setUnmapped={setUnmapped}
          unresolvedRequired={unresolvedRequired}
          editMode={editMode}
          onEditStructure={() => setStep('structure')}
          onBack={() => setStep(editMode ? 'structure' : 'schema')}
          onNext={() => setStep('finalize')}
        />
      )}

      {step === 'finalize' && (
        <FinalizeStep
          providerName={providerName}
          setProviderName={setProviderName}
          knownProviders={knownProviders}
          feedIdentifier={feedIdentifier}
          setFeedIdentifier={setFeedIdentifier}
          sourcePath={sourcePath}
          setSourcePath={setSourcePath}
          targetPath={targetPath}
          setTargetPath={setTargetPath}
          outputFormat={outputFormat}
          setOutputFormat={setOutputFormat}
          generatedCode={generatedCode}
          unresolvedRequired={unresolvedRequired}
          validation={validation}
          preview={preview}
          saved={saved}
          busy={busy}
          onValidate={runValidate}
          onSave={save}
          onDownload={downloadMapper}
          onGenerate={generate}
          onDownloadCode={downloadCode}
          onBack={() => setStep('review')}
        />
      )}
    </div>
  );
}

// ---------------------------------------------------------------------------
// Sub-steps
// ---------------------------------------------------------------------------

function Stepper({ current }: { current: number }) {
  return (
    <div className="flex items-center gap-2 flex-wrap">
      {STEPS.map((s, i) => (
        <div key={s.key} className="flex items-center gap-2">
          <div
            className={cn(
              'flex items-center gap-2 px-3 py-1.5 rounded-full text-sm',
              i === current
                ? 'bg-mahaaya-600 text-white'
                : i < current
                ? 'bg-mahaaya-100 text-mahaaya-800'
                : 'bg-gray-100 text-gray-500'
            )}
          >
            <span className="font-semibold">{i + 1}</span>
            {s.label}
          </div>
          {i < STEPS.length - 1 && <ArrowRight className="h-4 w-4 text-gray-300" />}
        </div>
      ))}
    </div>
  );
}

function Banner({ kind, children }: { kind: 'error' | 'success' | 'warn'; children: React.ReactNode }) {
  const styles = {
    error: 'border-red-300 bg-red-50 text-red-800',
    success: 'border-green-300 bg-green-50 text-green-800',
    warn: 'border-amber-300 bg-amber-50 text-amber-900',
  }[kind];
  const Icon = kind === 'success' ? CheckCircle2 : AlertTriangle;
  return (
    <div className={cn('border rounded-lg p-3 text-sm flex items-start gap-2', styles)}>
      <Icon className="h-5 w-5 flex-shrink-0 mt-0.5" />
      <div>{children}</div>
    </div>
  );
}

function StructureStep({
  detection,
  structure,
  setStructure,
  onReparse,
  onReDetect,
  onBack,
  onNext,
  busy,
}: {
  detection: DetectionResult;
  structure: SourceStructure;
  setStructure: (s: SourceStructure) => void;
  onReparse: (s: SourceStructure) => void;
  onReDetect: () => void;
  onBack: () => void;
  onNext: () => void;
  busy: boolean;
}) {
  // Update the structure locally and re-parse the sample so the preview/columns reflect the change.
  const upd = (patch: Partial<SourceStructure>) => {
    const next = { ...structure, ...patch };
    setStructure(next);
    onReparse(next);
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle>Confirm the detected structure</CardTitle>
        <CardDescription>
          Detected <Badge variant="secondary">{FORMAT_LABELS[structure.format]}</Badge> · encoding{' '}
          <Badge variant="secondary">{structure.encoding}</Badge> · {detection.columns.length} columns ·{' '}
          {detection.totalSampleRows} sample rows
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {detection.warnings.length > 0 && (
          <Banner kind="warn">
            <ul className="list-disc ml-4">
              {detection.warnings.map((w, i) => (
                <li key={i}>{w}</li>
              ))}
            </ul>
          </Banner>
        )}

        <div className="grid gap-3 sm:grid-cols-4">
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={structure.hasHeader} onChange={(e) => upd({ hasHeader: e.target.checked })} />
            Has header row
          </label>
          {structure.format !== 'fixedWidth' && structure.format !== 'excel' && (
            <div>
              <Label className="text-xs">Delimiter</Label>
              <Input
                value={structure.delimiter === '\t' ? '\\t' : structure.delimiter ?? ''}
                onChange={(e) => upd({ delimiter: e.target.value === '\\t' ? '\t' : e.target.value })}
                className="mt-1 h-8"
              />
            </div>
          )}
          <div>
            <Label className="text-xs">Skip leading rows</Label>
            <Input
              type="number"
              value={structure.skipLeadingRows}
              onChange={(e) => upd({ skipLeadingRows: parseInt(e.target.value) || 0 })}
              className="mt-1 h-8"
            />
          </div>
          <div>
            <Label className="text-xs">Skip trailing rows</Label>
            <Input
              type="number"
              value={structure.skipTrailingRows}
              onChange={(e) => upd({ skipTrailingRows: parseInt(e.target.value) || 0 })}
              className="mt-1 h-8"
            />
          </div>
        </div>

        {detection.availableSheets && detection.availableSheets.length > 1 && (
          <div>
            <Label className="text-xs">Sheet</Label>
            <select
              className="mt-1 border rounded-md h-8 px-2 text-sm"
              value={structure.sheetName ?? ''}
              onChange={(e) => upd({ sheetName: e.target.value })}
            >
              {detection.availableSheets.map((s) => (
                <option key={s} value={s}>
                  {s}
                </option>
              ))}
            </select>
          </div>
        )}

        <div className="overflow-x-auto border rounded-lg">
          <table className="w-full text-xs">
            <thead className="bg-gray-50">
              <tr>
                {detection.columns.map((c) => (
                  <th key={c.index} className="text-left px-2 py-1.5 font-semibold whitespace-nowrap">
                    {c.name}
                    <span className="ml-1 text-gray-400 font-normal">({c.inferredType})</span>
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {detection.sampleRows.slice(0, 8).map((row, ri) => (
                <tr key={ri} className="border-t">
                  {detection.columns.map((c) => (
                    <td key={c.index} className="px-2 py-1 whitespace-nowrap text-gray-700">
                      {row[c.index] ?? ''}
                    </td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        <div className="flex justify-between">
          <Button variant="outline" onClick={onBack}>
            <ArrowLeft className="h-4 w-4 mr-2" /> Back
          </Button>
          <div className="flex gap-2">
            <Button variant="outline" onClick={onReDetect} disabled={busy}>
              <RefreshCw className={cn('h-4 w-4 mr-2', busy && 'animate-spin')} /> Re-detect
            </Button>
            <Button onClick={onNext}>
              Next <ArrowRight className="h-4 w-4 ml-2" />
            </Button>
          </div>
        </div>
      </CardContent>
    </Card>
  );
}

function ReviewStep({
  usedAi,
  sourceColumns,
  lookupColumns,
  lookupJoins,
  setLookupJoins,
  availableLookups,
  mappings,
  setMappings,
  unmapped,
  setUnmapped,
  unresolvedRequired,
  editMode,
  onEditStructure,
  onBack,
  onNext,
}: {
  usedAi: boolean;
  sourceColumns: string[];
  lookupColumns: { value: string; label: string }[];
  lookupJoins: LookupJoin[];
  setLookupJoins: (j: LookupJoin[]) => void;
  availableLookups: LookupRow[];
  mappings: ColumnMapping[];
  setMappings: (m: ColumnMapping[]) => void;
  unmapped: UnmappedSourceColumn[];
  setUnmapped: (u: UnmappedSourceColumn[]) => void;
  unresolvedRequired: string[];
  editMode: boolean;
  onEditStructure: () => void;
  onBack: () => void;
  onNext: () => void;
}) {
  const update = (i: number, patch: Partial<ColumnMapping>) => {
    const next = [...mappings];
    next[i] = { ...next[i], ...patch };
    setMappings(next);
  };

  const setDisposition = (i: number, d: Disposition) => update(i, { disposition: d });

  const addTransform = (i: number, t: Transformation) => {
    const cur = mappings[i];
    update(i, {
      transformations: [...(cur.transformations || []), t],
      disposition: cur.disposition === 'pending' ? 'corrected' : cur.disposition,
    });
  };

  const removeTransform = (i: number, idx: number) => {
    const tr = [...(mappings[i].transformations || [])];
    tr.splice(idx, 1);
    update(i, { transformations: tr });
  };

  const addJoin = () =>
    setLookupJoins([
      ...lookupJoins,
      { lookupName: availableLookups[0]?.name ?? '', sourceColumn: '', lookupKeyColumn: '' },
    ]);
  const updateJoin = (i: number, patch: Partial<LookupJoin>) => {
    const next = [...lookupJoins];
    next[i] = { ...next[i], ...patch };
    setLookupJoins(next);
  };
  const removeJoin = (i: number) => setLookupJoins(lookupJoins.filter((_, idx) => idx !== i));

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <ListChecks className="h-5 w-5" /> Review column mappings
          {usedAi ? (
            <Badge className="bg-mahaaya-100 text-mahaaya-800">Mapsmith-suggested</Badge>
          ) : (
            <Badge variant="secondary">Name/type match</Badge>
          )}
        </CardTitle>
        <CardDescription>Accept, reject, or correct each target column. Required columns must be resolved.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {editMode && (
          <Banner kind="warn">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span>Editing a saved configuration. Change mappings, transforms, or structure, then re-save on the next step.</span>
              <Button size="sm" variant="outline" onClick={onEditStructure}>
                Edit structure / delimiter
              </Button>
            </div>
          </Banner>
        )}
        {unresolvedRequired.length > 0 && (
          <Banner kind="warn">
            Unresolved required columns: <strong>{unresolvedRequired.join(', ')}</strong>. Map a source column or set a
            default value.
          </Banner>
        )}

        {availableLookups.length > 0 && (
          <div className="rounded-lg border bg-mahaaya-50/40 p-3 space-y-2">
            <div className="text-sm font-medium text-gray-800">Lookup joins (optional)</div>
            <p className="text-xs text-gray-500">
              Left-join a stored lookup to enrich the source. Joined columns appear in the source dropdown as{' '}
              <code>lookup.column</code> and are embedded in the generated notebook.
            </p>
            {lookupJoins.map((j, i) => {
              const lk = availableLookups.find((l) => l.name === j.lookupName);
              return (
                <div key={i} className="flex flex-wrap items-end gap-2">
                  <div>
                    <Label className="text-xs">Lookup</Label>
                    <select
                      className="mt-1 border rounded-md h-8 px-2 text-sm"
                      value={j.lookupName}
                      onChange={(e) => updateJoin(i, { lookupName: e.target.value, lookupKeyColumn: '' })}
                    >
                      {availableLookups.map((l) => (
                        <option key={l.id} value={l.name}>
                          {l.name} ({l.rowCount})
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <Label className="text-xs">Source key</Label>
                    <select
                      className="mt-1 border rounded-md h-8 px-2 text-sm"
                      value={j.sourceColumn}
                      onChange={(e) => updateJoin(i, { sourceColumn: e.target.value })}
                    >
                      <option value="">select...</option>
                      {sourceColumns.map((s) => (
                        <option key={s} value={s}>
                          {s}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <Label className="text-xs">Lookup key</Label>
                    <select
                      className="mt-1 border rounded-md h-8 px-2 text-sm"
                      value={j.lookupKeyColumn}
                      onChange={(e) => updateJoin(i, { lookupKeyColumn: e.target.value })}
                    >
                      <option value="">select...</option>
                      {(lk?.columns ?? []).map((c) => (
                        <option key={c} value={c}>
                          {c}
                        </option>
                      ))}
                    </select>
                  </div>
                  <button
                    type="button"
                    onClick={() => removeJoin(i)}
                    className="text-gray-400 hover:text-red-600 p-1 mb-1"
                    aria-label="Remove join"
                  >
                    <Trash2 className="h-4 w-4" />
                  </button>
                </div>
              );
            })}
            <Button size="sm" variant="outline" onClick={addJoin}>
              + Add lookup join
            </Button>
          </div>
        )}

        <div className="overflow-x-auto border rounded-lg">
          <table className="w-full text-sm">
            <thead className="bg-gray-50">
              <tr>
                <th className="text-left px-3 py-2">Target column</th>
                <th className="text-left px-3 py-2">Source column</th>
                <th className="text-left px-3 py-2">Conf.</th>
                <th className="text-left px-3 py-2">Default</th>
                <th className="text-left px-3 py-2">Disposition</th>
              </tr>
            </thead>
            <tbody>
              {mappings.map((m, i) => (
                <tr key={m.targetColumn} className={cn('border-t align-top', m.disposition === 'rejected' && 'opacity-50')}>
                  <td className="px-3 py-2">
                    <div className="font-medium">{m.targetColumn}</div>
                    <div className="text-xs text-gray-500">
                      {m.targetDataType}
                      {m.required && <span className="text-red-600"> *required</span>}
                    </div>
                    {m.rationale && <div className="text-xs text-gray-400 mt-1 max-w-xs">{m.rationale}</div>}
                  </td>
                  <td className="px-3 py-2">
                        <select
                          className="border rounded-md h-8 px-2 text-sm w-40"
                          value={m.sourceColumn ?? ''}
                          onChange={(e) => {
                            const v = e.target.value;
                            update(i, {
                              sourceColumn: v || null,
                              sourceIndex: v ? sourceColumns.indexOf(v) : null,
                              disposition: m.disposition === 'pending' ? 'corrected' : m.disposition,
                            });
                          }}
                        >
                          <option value="">none</option>
                          {sourceColumns.map((s) => (
                            <option key={s} value={s}>
                              {s}
                            </option>
                          ))}
                          {lookupColumns.length > 0 && (
                            <optgroup label="Lookup columns">
                              {lookupColumns.map((lc) => (
                                <option key={lc.value} value={lc.value}>
                                  {lc.label}
                                </option>
                              ))}
                            </optgroup>
                          )}
                        </select>
                        <div className="mt-1 flex flex-wrap gap-1 items-center">
                          {(m.transformations || []).map((t, ti) => (
                            <span
                              key={ti}
                              className="inline-flex items-center gap-1 text-[11px] bg-gray-100 text-gray-600 rounded px-1.5 py-0.5"
                            >
                              {transformChipLabel(t)}
                              <button
                                type="button"
                                onClick={() => removeTransform(i, ti)}
                                className="text-gray-400 hover:text-red-600 leading-none"
                                aria-label="Remove transform"
                              >
                                ×
                              </button>
                            </span>
                          ))}
                          <select
                            className="text-[11px] border rounded px-1 py-0.5 bg-white text-gray-600"
                            value=""
                            onChange={(e) => {
                              const preset = TRANSFORM_PRESETS.find((x) => x.type === e.target.value);
                              if (preset) addTransform(i, preset.make());
                              e.target.value = '';
                            }}
                          >
                            <option value="">+ transform</option>
                            {TRANSFORM_PRESETS.map((p) => (
                              <option key={p.type} value={p.type}>
                                {p.label}
                              </option>
                            ))}
                          </select>
                        </div>
                  </td>
                  <td className="px-3 py-2">
                    <Badge className={confidenceColor(m.confidence)}>{Math.round(m.confidence * 100)}%</Badge>
                  </td>
                  <td className="px-3 py-2">
                    <Input
                      value={m.defaultValue ?? ''}
                      onChange={(e) => update(i, { defaultValue: e.target.value || null })}
                      placeholder="-"
                      className="h-8 w-24"
                    />
                  </td>
                  <td className="px-3 py-2">
                    <div className="flex gap-1">
                      {(['accepted', 'corrected', 'rejected'] as Disposition[]).map((d) => (
                        <button
                          key={d}
                          onClick={() => setDisposition(i, d)}
                          className={cn(
                            'px-2 py-1 rounded text-xs capitalize border',
                            m.disposition === d
                              ? d === 'rejected'
                                ? 'bg-red-600 text-white border-red-600'
                                : 'bg-mahaaya-600 text-white border-mahaaya-600'
                              : 'bg-white text-gray-600 hover:bg-gray-50'
                          )}
                        >
                          {d === 'accepted' ? 'Accept' : d === 'corrected' ? 'Correct' : 'Reject'}
                        </button>
                      ))}
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>

        {unmapped.length > 0 && (
          <div>
            <div className="text-sm font-medium text-gray-700 mb-2">Unmapped source columns</div>
            <div className="flex flex-wrap gap-2">
              {unmapped.map((u, i) => (
                <button
                  key={u.sourceColumn}
                  onClick={() => {
                    const next = [...unmapped];
                    next[i] = { ...u, action: u.action === 'ignored' ? 'pending' : 'ignored' };
                    setUnmapped(next);
                  }}
                  className={cn(
                    'px-2 py-1 rounded text-xs border',
                    u.action === 'ignored' ? 'bg-gray-200 text-gray-500 line-through' : 'bg-white text-gray-700'
                  )}
                >
                  {u.sourceColumn} {u.action === 'ignored' ? '(ignored)' : '(click to ignore)'}
                </button>
              ))}
            </div>
          </div>
        )}

        <div className="flex justify-between">
          <Button variant="outline" onClick={onBack}>
            <ArrowLeft className="h-4 w-4 mr-2" /> Back
          </Button>
          <Button onClick={onNext}>
            Next <ArrowRight className="h-4 w-4 ml-2" />
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

function FinalizeStep({
  providerName,
  setProviderName,
  knownProviders,
  feedIdentifier,
  setFeedIdentifier,
  sourcePath,
  setSourcePath,
  targetPath,
  setTargetPath,
  outputFormat,
  setOutputFormat,
  generatedCode,
  unresolvedRequired,
  validation,
  preview,
  saved,
  busy,
  onValidate,
  onSave,
  onDownload,
  onGenerate,
  onDownloadCode,
  onBack,
}: {
  providerName: string;
  setProviderName: (s: string) => void;
  knownProviders: string[];
  feedIdentifier: string;
  setFeedIdentifier: (s: string) => void;
  sourcePath: string;
  setSourcePath: (s: string) => void;
  targetPath: string;
  setTargetPath: (s: string) => void;
  outputFormat: 'csv' | 'json' | 'parquet' | 'delta';
  setOutputFormat: (f: 'csv' | 'json' | 'parquet' | 'delta') => void;
  generatedCode: string | null;
  unresolvedRequired: string[];
  validation: ValidationReport | null;
  preview: { header: string[]; rows: string[][] } | null;
  saved: string | null;
  busy: boolean;
  onValidate: () => void;
  onSave: (activate: boolean) => void;
  onDownload: () => void;
  onGenerate: () => void;
  onDownloadCode: () => void;
  onBack: () => void;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Connection &amp; code</CardTitle>
        <CardDescription>
          Set the source and target storage locations, then generate PySpark code to run in Microsoft Fabric. Auth is
          handled by your Fabric workspace, so no secrets are included.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-3 sm:grid-cols-2">
          <div>
            <Label>Provider name *</Label>
            <Input
              value={providerName}
              onChange={(e) => setProviderName(e.target.value)}
              placeholder="Pick an existing provider or type a new one"
              className="mt-1"
              list="mapsmith-known-providers"
            />
            <datalist id="mapsmith-known-providers">
              {knownProviders.map((p) => (
                <option key={p} value={p} />
              ))}
            </datalist>
            {knownProviders.length > 0 && (
              <p className="text-xs text-gray-500 mt-1">
                {knownProviders.length} saved provider{knownProviders.length === 1 ? '' : 's'} available. Start typing to
                pick one, or enter a new name.
              </p>
            )}
          </div>
          <div>
            <Label>Feed identifier (optional)</Label>
            <Input value={feedIdentifier} onChange={(e) => setFeedIdentifier(e.target.value)} placeholder="orders-daily" className="mt-1" />
          </div>
        </div>

        <div className="rounded-lg border bg-mahaaya-50/50 p-3 space-y-3">
          <div className="text-sm font-medium text-gray-800 flex items-center gap-2">
            <Database className="h-4 w-4 text-mahaaya-700" /> Source &amp; target locations (Microsoft Fabric)
          </div>
          <p className="text-xs text-gray-500">
            Azure Storage paths the generated code reads from and writes to. Use the <code>abfss://</code> form, for
            example <code>abfss://container@account.dfs.core.windows.net/path</code>.
          </p>
          <div className="grid gap-3 sm:grid-cols-2">
            <div>
              <Label>Source path</Label>
              <Input
                value={sourcePath}
                onChange={(e) => setSourcePath(e.target.value)}
                placeholder="abfss://raw@account.dfs.core.windows.net/provider/incoming/"
                className="mt-1 font-mono text-xs"
              />
            </div>
            <div>
              <Label>Target path</Label>
              <Input
                value={targetPath}
                onChange={(e) => setTargetPath(e.target.value)}
                placeholder="abfss://curated@account.dfs.core.windows.net/provider/conformed/"
                className="mt-1 font-mono text-xs"
              />
            </div>
          </div>
          <div className="sm:w-1/3">
            <Label>Output format</Label>
            <select
              className="mt-1 w-full border rounded-md h-9 px-2 text-sm"
              value={outputFormat}
              onChange={(e) => setOutputFormat(e.target.value as 'csv' | 'json' | 'parquet' | 'delta')}
            >
              <option value="parquet">Parquet</option>
              <option value="delta">Delta</option>
              <option value="json">JSON</option>
              <option value="csv">CSV</option>
            </select>
          </div>
        </div>

        {saved && <Banner kind="success">{saved}</Banner>}

        <div className="flex flex-wrap gap-2">
          <Button onClick={onGenerate} disabled={busy || unresolvedRequired.length > 0}>
            {busy ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <FileCode2 className="h-4 w-4 mr-2" />}
            Generate PySpark code
          </Button>
          <Button variant="outline" onClick={onValidate} disabled={busy}>
            <CheckCircle2 className="h-4 w-4 mr-2" /> Validate sample
          </Button>
          <Button variant="outline" onClick={onDownload}>
            <Download className="h-4 w-4 mr-2" /> Download mapper JSON
          </Button>
          <Button onClick={() => onSave(false)} disabled={busy} variant="outline">
            <Save className="h-4 w-4 mr-2" /> Save draft
          </Button>
          <Button onClick={() => onSave(true)} disabled={busy || unresolvedRequired.length > 0} variant="outline">
            <Save className="h-4 w-4 mr-2" /> Save &amp; activate
          </Button>
        </div>

        {generatedCode && (
          <div className="space-y-2">
            <div className="flex items-center justify-between">
              <div className="text-sm font-medium text-gray-800">Generated PySpark (Microsoft Fabric)</div>
              <Button size="sm" onClick={onDownloadCode}>
                <Download className="h-4 w-4 mr-2" /> Download notebook (.ipynb)
              </Button>
            </div>
            <pre className="max-h-96 overflow-auto rounded-lg border bg-gray-900 text-gray-100 text-xs p-3 leading-relaxed">
              <code>{generatedCode}</code>
            </pre>
          </div>
        )}

        {unresolvedRequired.length > 0 && (
          <Banner kind="warn">Resolve required columns before activating: {unresolvedRequired.join(', ')}</Banner>
        )}

        {validation && (
          <div className="space-y-3">
            <div className="flex flex-wrap gap-3 text-sm">
              <Badge variant="secondary">Rows: {validation.totalRows}</Badge>
              <Badge className="bg-green-100 text-green-800">Passed: {validation.passedRows}</Badge>
              <Badge className={validation.failedRows ? 'bg-red-100 text-red-700' : 'bg-gray-100 text-gray-600'}>
                Failed: {validation.failedRows}
              </Badge>
              <Badge variant="secondary">Error rate: {validation.errorRatePct}%</Badge>
            </div>
            {validation.errors.length > 0 && (
              <div className="max-h-40 overflow-y-auto border rounded-lg text-xs">
                <table className="w-full">
                  <thead className="bg-gray-50 sticky top-0">
                    <tr>
                      <th className="text-left px-2 py-1">Row</th>
                      <th className="text-left px-2 py-1">Column</th>
                      <th className="text-left px-2 py-1">Rule</th>
                      <th className="text-left px-2 py-1">Message</th>
                    </tr>
                  </thead>
                  <tbody>
                    {validation.errors.slice(0, 100).map((e, i) => (
                      <tr key={i} className="border-t">
                        <td className="px-2 py-1">{e.rowIndex}</td>
                        <td className="px-2 py-1">{e.targetColumn}</td>
                        <td className="px-2 py-1">{e.rule}</td>
                        <td className="px-2 py-1 text-gray-600">{e.message}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {preview && (
              <div className="overflow-x-auto border rounded-lg">
                <table className="w-full text-xs">
                  <thead className="bg-gray-50">
                    <tr>
                      {preview.header.map((h) => (
                        <th key={h} className="text-left px-2 py-1.5 font-semibold whitespace-nowrap">
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {preview.rows.map((row, ri) => (
                      <tr key={ri} className="border-t">
                        {row.map((c, ci) => (
                          <td key={ci} className="px-2 py-1 whitespace-nowrap text-gray-700">
                            {c}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}

        <div className="flex justify-start">
          <Button variant="outline" onClick={onBack}>
            <ArrowLeft className="h-4 w-4 mr-2" /> Back
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}


// ---------------------------------------------------------------------------
// Registry panel (reuse / process)
// ---------------------------------------------------------------------------

function RegistryPanel({ onEdit }: { onEdit: (id: string) => void }) {
  const [configs, setConfigs] = useState<ConfigRow[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<ConfigRow | null>(null);
  const [sourcePath, setSourcePath] = useState('');
  const [targetPath, setTargetPath] = useState('');
  const [format, setFormat] = useState<'csv' | 'json' | 'parquet' | 'delta'>('parquet');
  const [code, setCode] = useState<string | null>(null);
  const [notebook, setNotebook] = useState<string | null>(null);
  const [notebookName, setNotebookName] = useState<string>('mapsmith.ipynb');
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await fetch('/api/accelerators/mapsmith/configs');
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Failed to load');
      setConfigs(data.configs);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    load();
  }, [load]);

  // Prefill paths/format from the selected config's saved output.
  useEffect(() => {
    setCode(null);
    if (!selected) return;
    let cancelled = false;
    (async () => {
      try {
        const res = await fetch(`/api/accelerators/mapsmith/configs/${selected.id}`);
        const data = await res.json();
        if (cancelled || !res.ok) return;
        const out = data.config?.fileMapperConfig?.output ?? {};
        setSourcePath(out.sourcePath ?? '');
        setTargetPath(out.targetPath ?? '');
        setFormat(out.format ?? 'parquet');
      } catch {
        /* ignore */
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [selected]);

  const generate = useCallback(async () => {
    if (!selected) return;
    setBusy(true);
    setError(null);
    try {
      const res = await fetch('/api/accelerators/mapsmith/generate-pyspark', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ configId: selected.id, sourcePath, targetPath, format }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(data.error || 'Generation failed');
      setCode(data.code);
      setNotebook(data.notebook ?? null);
      setNotebookName(data.filename ?? 'mapsmith.ipynb');
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }, [selected, sourcePath, targetPath, format]);

  const downloadCode = useCallback(() => {
    if (!notebook) return;
    const blob = new Blob([notebook], { type: 'application/x-ipynb+json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = notebookName;
    a.click();
    URL.revokeObjectURL(url);
  }, [notebook, notebookName]);

  const updateStatus = useCallback(
    async (id: string, status: string) => {
      await fetch(`/api/accelerators/mapsmith/configs/${id}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status }),
      });
      load();
    },
    [load]
  );

  const removeConfig = useCallback(
    async (id: string, name: string, feed: string) => {
      const label = feed ? `"${name}" (feed: ${feed})` : `"${name}"`;
      if (!window.confirm(`Delete the configuration ${label}? This removes it from the registry and cannot be undone.`)) {
        return;
      }
      setError(null);
      try {
        const res = await fetch(`/api/accelerators/mapsmith/configs/${id}`, { method: 'DELETE' });
        if (!res.ok) {
          const d = await res.json();
          throw new Error(d.error || 'Delete failed');
        }
        setSelected((cur) => (cur?.id === id ? null : cur));
        load();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    },
    [load]
  );

  return (
    <div className="space-y-4">
      {error && <Banner kind="error">{error}</Banner>}
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Database className="h-5 w-5" /> Configuration registry
          </CardTitle>
          <CardDescription>
            Saved mappers. Use the pencil to edit everything (structure, delimiter, mappings, paths), or select a row to
            generate PySpark code for Microsoft Fabric.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {loading ? (
            <div className="flex items-center gap-2 text-gray-500 text-sm">
              <Loader2 className="h-4 w-4 animate-spin" /> Loading…
            </div>
          ) : configs.length === 0 ? (
            <p className="text-sm text-gray-500">No saved configurations yet. Build one in the “Build a Mapper” tab.</p>
          ) : (
            <div className="overflow-x-auto border rounded-lg">
              <table className="w-full text-sm">
                <thead className="bg-gray-50">
                  <tr>
                    <th className="text-left px-3 py-2">Provider</th>
                    <th className="text-left px-3 py-2">File type</th>
                    <th className="text-left px-3 py-2">Feed</th>
                    <th className="text-left px-3 py-2">Status</th>
                    <th className="text-left px-3 py-2">v</th>
                    <th className="text-left px-3 py-2">Updated</th>
                    <th className="px-3 py-2"></th>
                  </tr>
                </thead>
                <tbody>
                  {configs.map((c) => (
                    <tr
                      key={c.id}
                      className={cn('border-t cursor-pointer hover:bg-gray-50', selected?.id === c.id && 'bg-mahaaya-50')}
                      onClick={() => setSelected(c)}
                    >
                      <td className="px-3 py-2 font-medium">{c.providerName}</td>
                      <td className="px-3 py-2">{c.fileType}</td>
                      <td className="px-3 py-2">{c.feedIdentifier || '-'}</td>
                      <td className="px-3 py-2">
                        <Badge
                          className={
                            c.status === 'ACTIVE'
                              ? 'bg-green-100 text-green-800'
                              : c.status === 'DRAFT'
                              ? 'bg-amber-100 text-amber-800'
                              : 'bg-gray-100 text-gray-600'
                          }
                        >
                          {c.status}
                        </Badge>
                      </td>
                      <td className="px-3 py-2">{c.version}</td>
                      <td className="px-3 py-2 text-gray-500">
                        {c.updatedAt ? new Date(c.updatedAt).toLocaleString() : '-'}
                      </td>
                      <td className="px-3 py-2">
                        <div className="flex items-center gap-2">
                          <select
                            className="border rounded h-7 px-1 text-xs"
                            value={c.status}
                            onClick={(e) => e.stopPropagation()}
                            onChange={(e) => updateStatus(c.id, e.target.value)}
                          >
                            {['DRAFT', 'ACTIVE', 'INACTIVE', 'DEPRECATED'].map((s) => (
                              <option key={s} value={s}>
                                {s}
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            title="Edit configuration"
                            aria-label="Edit configuration"
                            className="text-gray-400 hover:text-mahaaya-700 p-1"
                            onClick={(e) => {
                              e.stopPropagation();
                              onEdit(c.id);
                            }}
                          >
                            <Pencil className="h-4 w-4" />
                          </button>
                          <button
                            type="button"
                            title="Delete configuration"
                            aria-label="Delete configuration"
                            className="text-gray-400 hover:text-red-600 p-1"
                            onClick={(e) => {
                              e.stopPropagation();
                              removeConfig(c.id, c.providerName, c.feedIdentifier);
                            }}
                          >
                            <Trash2 className="h-4 w-4" />
                          </button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </CardContent>
      </Card>

      {selected && (
        <Card>
          <CardHeader>
            <div className="flex items-start justify-between gap-2">
              <div>
                <CardTitle className="flex items-center gap-2">
                  <FileCode2 className="h-5 w-5" /> Generate PySpark: {selected.providerName}
                </CardTitle>
                <CardDescription>
                  Generate a Microsoft Fabric notebook for the saved mapper, or edit the full mapping.
                </CardDescription>
              </div>
              <Button size="sm" variant="outline" onClick={() => onEdit(selected.id)}>
                <Pencil className="h-4 w-4 mr-2" /> Edit mapping
              </Button>
            </div>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2">
              <div>
                <Label>Source path</Label>
                <Input
                  value={sourcePath}
                  onChange={(e) => setSourcePath(e.target.value)}
                  placeholder="abfss://raw@account.dfs.core.windows.net/provider/incoming/"
                  className="mt-1 font-mono text-xs"
                />
              </div>
              <div>
                <Label>Target path</Label>
                <Input
                  value={targetPath}
                  onChange={(e) => setTargetPath(e.target.value)}
                  placeholder="abfss://curated@account.dfs.core.windows.net/provider/conformed/"
                  className="mt-1 font-mono text-xs"
                />
              </div>
            </div>
            <div className="sm:w-1/3">
              <Label>Output format</Label>
              <select
                className="mt-1 w-full border rounded-md h-9 px-2 text-sm"
                value={format}
                onChange={(e) => setFormat(e.target.value as 'csv' | 'json' | 'parquet' | 'delta')}
              >
                <option value="parquet">Parquet</option>
                <option value="delta">Delta</option>
                <option value="json">JSON</option>
                <option value="csv">CSV</option>
              </select>
            </div>

            <div className="flex gap-2">
              <Button onClick={generate} disabled={busy}>
                {busy ? <Loader2 className="h-4 w-4 mr-2 animate-spin" /> : <FileCode2 className="h-4 w-4 mr-2" />}
                Generate PySpark code
              </Button>
              {code && (
                <Button variant="outline" onClick={downloadCode}>
                  <Download className="h-4 w-4 mr-2" /> Download notebook (.ipynb)
                </Button>
              )}
            </div>

            {code && (
              <pre className="max-h-96 overflow-auto rounded-lg border bg-gray-900 text-gray-100 text-xs p-3 leading-relaxed">
                <code>{code}</code>
              </pre>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
