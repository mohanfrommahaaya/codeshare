/**
 * Mahaaya Mapsmith - transformation engine (BR-032).
 * Applies a chain of transformations to a source value, producing a target value.
 */
import type { Transformation, MapsmithDataType } from './types';

function titleCase(s: string): string {
  return s.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
}

/** Minimal date parser supporting common explicit formats → ISO yyyy-MM-dd. */
function parseDateToken(value: string, sourceFormat?: string, targetFormat?: string): string {
  const v = value.trim();
  if (!v) return '';
  let y = 0;
  let m = 0;
  let d = 0;

  if (sourceFormat) {
    const fmt = sourceFormat;
    const digits = v.replace(/[^0-9]/g, '');
    const get = (token: string): number => {
      const idx = fmt.indexOf(token);
      if (idx < 0) return 0;
      // Count position by stripping non-token chars before it (approximation for fixed-width formats).
      const cleanFmt = fmt.replace(/[^yMdHms]/g, '');
      const pos = cleanFmt.indexOf(token);
      return parseInt(digits.substr(pos, token.length), 10) || 0;
    };
    if (/yyyy/.test(fmt)) y = get('yyyy');
    else if (/yy/.test(fmt)) {
      const yy = get('yy');
      y = yy < 50 ? 2000 + yy : 1900 + yy;
    }
    m = get('MM');
    d = get('dd');
  } else {
    // Try ISO and common slash forms.
    const iso = v.match(/^(\d{4})-(\d{2})-(\d{2})/);
    const slash = v.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2,4})/);
    if (iso) {
      y = +iso[1];
      m = +iso[2];
      d = +iso[3];
    } else if (slash) {
      m = +slash[1];
      d = +slash[2];
      y = +slash[3];
      if (y < 100) y = y < 50 ? 2000 + y : 1900 + y;
    } else {
      return v; // leave untouched if unrecognized
    }
  }

  if (!y || !m || !d) return v;
  const pad = (n: number, w = 2) => String(n).padStart(w, '0');
  const iso = `${pad(y, 4)}-${pad(m)}-${pad(d)}`;
  if (!targetFormat || targetFormat === 'yyyy-MM-dd') return iso;
  return targetFormat
    .replace('yyyy', pad(y, 4))
    .replace('MM', pad(m))
    .replace('dd', pad(d));
}

export function castValue(value: string, to: MapsmithDataType): string {
  const v = value.trim();
  if (v === '') return '';
  switch (to) {
    case 'integer': {
      const n = parseInt(v.replace(/[, ]/g, ''), 10);
      return Number.isFinite(n) ? String(n) : v;
    }
    case 'decimal': {
      const n = parseFloat(v.replace(/[, ]/g, ''));
      return Number.isFinite(n) ? String(n) : v;
    }
    case 'boolean': {
      if (/^(true|yes|y|1)$/i.test(v)) return 'true';
      if (/^(false|no|n|0)$/i.test(v)) return 'false';
      return v;
    }
    case 'date':
      return parseDateToken(v);
    default:
      return v;
  }
}

export interface TransformContext {
  /** All source cells for the current row, keyed by source column name. */
  row: Record<string, string>;
}

export function applyTransformation(
  value: string,
  t: Transformation,
  ctx: TransformContext
): string {
  switch (t.type) {
    case 'trim':
      return value.trim();
    case 'upperCase':
      return value.toUpperCase();
    case 'lowerCase':
      return value.toLowerCase();
    case 'titleCase':
      return titleCase(value);
    case 'cast':
      return t.to ? castValue(value, t.to) : value;
    case 'parseDate':
      return parseDateToken(value, t.sourceFormat, t.targetFormat);
    case 'replace': {
      if (t.find == null) return value;
      if (t.useRegex) {
        try {
          return value.replace(new RegExp(t.find, 'g'), t.replaceWith ?? '');
        } catch {
          return value;
        }
      }
      return value.split(t.find).join(t.replaceWith ?? '');
    }
    case 'substring': {
      const start = t.start ?? 0;
      return t.length != null ? value.substr(start, t.length) : value.substring(start);
    }
    case 'split': {
      if (!t.separator) return value;
      const parts = value.split(t.separator);
      return parts[t.partIndex ?? 0] ?? '';
    }
    case 'concat': {
      const extras = (t.withColumns ?? []).map((c) => ctx.row[c] ?? '');
      return [value, ...extras].join(t.with ?? '');
    }
    case 'lookup':
      return t.map?.[value] ?? t.map?.[value.trim()] ?? value;
    case 'defaultIfEmpty':
      return value.trim() === '' ? t.value ?? '' : value;
    case 'digitsOnly':
      return value.replace(/\D/g, '');
    case 'formatSsn': {
      const digits = value.replace(/\D/g, '');
      if (digits.length === 9) {
        return `${digits.slice(0, 3)}-${digits.slice(3, 5)}-${digits.slice(5)}`;
      }
      return value; // leave non-9-digit values untouched
    }
    default:
      return value;
  }
}

export function applyTransformations(
  value: string,
  transformations: Transformation[],
  ctx: TransformContext
): string {
  return transformations.reduce((acc, t) => applyTransformation(acc, t, ctx), value);
}
