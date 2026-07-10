/**
 * Mahaaya Mapsmith - Azure Data Lake Storage Gen2 output writer.
 *
 * Per-provider flexibility: a mapper's output references a named STORAGE PROFILE, which
 * resolves to a storage account + credentials held in App Settings (never in the DB).
 * Different providers can target different accounts / containers / folders.
 *
 * Supported auth methods (default profile shown; named profiles use the ADLS_PROFILE_<KEY>_ prefix):
 *   1. Connection string   ADLS_CONNECTION_STRING
 *   2. Account key         ADLS_ACCOUNT_NAME + ADLS_ACCOUNT_KEY
 *   3. SAS token           ADLS_ACCOUNT_NAME + ADLS_SAS_TOKEN
 *   4. Service principal   ADLS_ACCOUNT_NAME + ADLS_TENANT_ID + ADLS_CLIENT_ID + ADLS_CLIENT_SECRET
 *   5. Managed identity    ADLS_ACCOUNT_NAME + ADLS_AUTH_TYPE=managedIdentity
 *                          (+ ADLS_MANAGED_IDENTITY_CLIENT_ID for user-assigned)
 *   6. Default credential  ADLS_ACCOUNT_NAME + ADLS_AUTH_TYPE=default (DefaultAzureCredential chain)
 *
 * Optional ADLS_AUTH_TYPE / ADLS_PROFILE_<KEY>_AUTH_TYPE forces a method; otherwise it is inferred
 * from which values are present (precedence: connStr → key → SAS → service principal → managed identity).
 * ADLS_FILESYSTEM / _FILESYSTEM = default container; ADLS_BASE_PATH / _BASE_PATH = default base folder.
 */
import {
  DataLakeServiceClient,
  StorageSharedKeyCredential,
} from '@azure/storage-file-datalake';
import {
  DefaultAzureCredential,
  ManagedIdentityCredential,
  ClientSecretCredential,
  type TokenCredential,
} from '@azure/identity';
import { getStorageConfig, listStorageConfigs } from './persist';

export type AdlsAuthType =
  | 'connectionString'
  | 'accountKey'
  | 'sasToken'
  | 'servicePrincipal'
  | 'managedIdentity'
  | 'default'
  | 'none';

export function normalizeProfileKey(name: string): string {
  return name.trim().toUpperCase().replace(/[^A-Z0-9]+/g, '_').replace(/^_+|_+$/g, '');
}

interface ResolvedProfile {
  connectionString?: string;
  accountName?: string;
  accountKey?: string;
  sasToken?: string;
  tenantId?: string;
  clientId?: string;
  clientSecret?: string;
  managedIdentityClientId?: string;
  authTypeOverride?: string;
  filesystem?: string;
  basePath?: string;
}

function readProfileEnv(profileKey?: string): ResolvedProfile {
  const p = profileKey ? `ADLS_PROFILE_${normalizeProfileKey(profileKey)}_` : 'ADLS_';
  const v = (suffix: string) => process.env[`${p}${suffix}`];
  return {
    connectionString: v('CONNECTION_STRING'),
    accountName: v('ACCOUNT_NAME'),
    accountKey: v('ACCOUNT_KEY'),
    sasToken: v('SAS_TOKEN'),
    tenantId: v('TENANT_ID'),
    clientId: v('CLIENT_ID'),
    clientSecret: v('CLIENT_SECRET'),
    managedIdentityClientId: v('MANAGED_IDENTITY_CLIENT_ID'),
    authTypeOverride: v('AUTH_TYPE'),
    filesystem: v('FILESYSTEM'),
    basePath: v('BASE_PATH'),
  };
}

/** Determine the auth method for a profile (explicit override wins, else inferred). */
function resolveAuthType(p: ResolvedProfile): AdlsAuthType {
  const override = p.authTypeOverride?.trim().toLowerCase();
  if (override) {
    if (override === 'connectionstring') return 'connectionString';
    if (override === 'accountkey' || override === 'sharedkey') return 'accountKey';
    if (override === 'sas' || override === 'sastoken') return 'sasToken';
    if (override === 'serviceprincipal' || override === 'sp') return 'servicePrincipal';
    if (override === 'managedidentity' || override === 'msi' || override === 'mi') return 'managedIdentity';
    if (override === 'default' || override === 'defaultcredential') return 'default';
  }
  if (p.connectionString) return 'connectionString';
  if (p.accountName && p.accountKey) return 'accountKey';
  if (p.accountName && p.sasToken) return 'sasToken';
  if (p.accountName && p.tenantId && p.clientId && p.clientSecret) return 'servicePrincipal';
  if (p.accountName && p.managedIdentityClientId) return 'managedIdentity';
  return 'none';
}

function describeAuth(p: ResolvedProfile): AdlsAuthType {
  const t = resolveAuthType(p);
  // An account name with an explicit MI/default override (no inline creds) is still usable.
  if (t === 'none' && p.accountName) {
    const o = p.authTypeOverride?.trim().toLowerCase();
    if (o === 'managedidentity' || o === 'msi' || o === 'mi') return 'managedIdentity';
    if (o === 'default' || o === 'defaultcredential') return 'default';
  }
  return t;
}

function profileHasCredentials(p: ResolvedProfile): boolean {
  return describeAuth(p) !== 'none';
}

/** True if a usable env credential set exists for the given (optional) profile. */
export function isAdlsConfigured(profileKey?: string): boolean {
  return profileHasCredentials(readProfileEnv(profileKey));
}

/**
 * Resolve a profile from the in-app DB config first (managed identity, no secrets),
 * then fall back to App Settings (env). DB config wins when both exist.
 */
export async function resolveProfile(profileKey?: string): Promise<ResolvedProfile> {
  try {
    const db = await getStorageConfig(profileKey ?? '');
    if (db && db.accountName) {
      return {
        accountName: db.accountName,
        managedIdentityClientId: db.managedIdentityClientId ?? undefined,
        filesystem: db.filesystem ?? undefined,
        basePath: db.basePath ?? undefined,
        authTypeOverride: 'managedIdentity',
      };
    }
  } catch {
    /* DB unavailable: fall back to env */
  }
  return readProfileEnv(profileKey);
}

/** DB-aware configured check (in-app config or App Settings). */
export async function isAdlsConfiguredAsync(profileKey?: string): Promise<boolean> {
  return profileHasCredentials(await resolveProfile(profileKey));
}

/** DB-aware auth type for the default account. */
export async function defaultAuthTypeAsync(): Promise<AdlsAuthType> {
  return describeAuth(await resolveProfile());
}

/** Merge env-defined and in-app (DB) named profiles for the wizard picker. */
export async function listStorageProfilesAsync(): Promise<
  { key: string; filesystem?: string; authType: AdlsAuthType; source: 'app' | 'env' }[]
> {
  const out = new Map<string, { key: string; filesystem?: string; authType: AdlsAuthType; source: 'app' | 'env' }>();
  for (const p of listStorageProfiles()) {
    out.set(p.key, { ...p, source: 'env' });
  }
  try {
    const dbConfigs = await listStorageConfigs();
    for (const c of dbConfigs) {
      if (!c.name) continue; // name "" is the default account, not a named profile
      out.set(c.name, {
        key: c.name,
        filesystem: c.filesystem ?? undefined,
        authType: 'managedIdentity',
        source: 'app',
      });
    }
  } catch {
    /* ignore DB errors */
  }
  return Array.from(out.values()).sort((a, b) => a.key.localeCompare(b.key));
}

/** Discover configured named profiles (names + default filesystem + auth type only; no secrets). */
export function listStorageProfiles(): { key: string; filesystem?: string; authType: AdlsAuthType }[] {
  const keys = new Set<string>();
  const re = /^ADLS_PROFILE_([A-Z0-9_]+?)_(CONNECTION_STRING|ACCOUNT_NAME)$/;
  for (const name of Object.keys(process.env)) {
    const m = name.match(re);
    if (m) keys.add(m[1]);
  }
  return Array.from(keys)
    .sort()
    .map((key) => {
      const prof = readProfileEnv(key);
      return { key, filesystem: prof.filesystem, authType: describeAuth(prof) };
    });
}

/** Auth type configured for the default (unnamed) account. */
export function defaultAuthType(): AdlsAuthType {
  return describeAuth(readProfileEnv());
}

function getServiceClient(p: ResolvedProfile): DataLakeServiceClient {
  const authType = describeAuth(p);
  if (authType === 'connectionString' && p.connectionString) {
    return DataLakeServiceClient.fromConnectionString(p.connectionString);
  }
  if (!p.accountName) throw new Error('ADLS profile is missing an account name / connection string.');
  const url = `https://${p.accountName}.dfs.core.windows.net`;

  switch (authType) {
    case 'accountKey': {
      const cred = new StorageSharedKeyCredential(p.accountName, p.accountKey!);
      return new DataLakeServiceClient(url, cred);
    }
    case 'sasToken': {
      const token = p.sasToken!.startsWith('?') ? p.sasToken! : `?${p.sasToken!}`;
      return new DataLakeServiceClient(`${url}${token}`);
    }
    case 'servicePrincipal': {
      const cred: TokenCredential = new ClientSecretCredential(p.tenantId!, p.clientId!, p.clientSecret!);
      return new DataLakeServiceClient(url, cred);
    }
    case 'managedIdentity': {
      const cred: TokenCredential = p.managedIdentityClientId
        ? new ManagedIdentityCredential(p.managedIdentityClientId)
        : new ManagedIdentityCredential();
      return new DataLakeServiceClient(url, cred);
    }
    case 'default': {
      const cred: TokenCredential = new DefaultAzureCredential();
      return new DataLakeServiceClient(url, cred);
    }
    default:
      throw new Error('ADLS profile has no usable credentials.');
  }
}

function joinPath(...parts: (string | undefined)[]): string {
  return parts
    .filter((p): p is string => Boolean(p && p.length))
    .map((p) => p.replace(/^\/+|\/+$/g, ''))
    .filter(Boolean)
    .join('/');
}

export interface WriteResult {
  /** abfss-style logical path of the written file. */
  path: string;
  bytesWritten: number;
  authType: AdlsAuthType;
}

export interface WriteOptions {
  /** Named storage profile → selects account + credentials. Blank = default profile. */
  storageProfile?: string;
  /** Per-provider filesystem (container); falls back to the profile's default filesystem. */
  filesystem?: string;
  /** Per-provider base path prepended to relativePath (after the profile/global base path). */
  basePath?: string;
}

/** Write a binary payload (CSV/JSON/Parquet) to ADLS Gen2, auto-creating the container. */
export async function writeBufferToAdls(
  relativePath: string,
  buffer: Buffer,
  opts: WriteOptions = {}
): Promise<WriteResult> {
  const profile = await resolveProfile(opts.storageProfile);
  const authType = describeAuth(profile);
  if (authType === 'none') {
    throw new Error(
      opts.storageProfile
        ? `Storage profile "${opts.storageProfile}" is not configured.`
        : 'Default ADLS store is not configured (in-app config or App Settings).'
    );
  }

  const filesystem = opts.filesystem || profile.filesystem;
  if (!filesystem) {
    throw new Error('No target filesystem (set a per-provider filesystem or a profile/global default).');
  }

  const service = getServiceClient(profile);
  const fsClient = service.getFileSystemClient(filesystem);
  // Auto-create the container so a missing filesystem does not silently drop output.
  await fsClient.createIfNotExists();

  const fullPath = joinPath(profile.basePath, opts.basePath, relativePath);
  const fileClient = fsClient.getFileClient(fullPath);

  await fileClient.create();
  if (buffer.length > 0) {
    await fileClient.append(buffer, 0, buffer.length);
  }
  await fileClient.flush(buffer.length);

  const account = profile.accountName || extractAccountName(profile.connectionString) || 'account';
  return {
    path: `abfss://${filesystem}@${account}.dfs.core.windows.net/${fullPath}`,
    bytesWritten: buffer.length,
    authType,
  };
}

/** Write a UTF-8 text payload to ADLS Gen2. */
export async function writeTextToAdls(
  relativePath: string,
  content: string,
  opts: WriteOptions = {}
): Promise<WriteResult> {
  return writeBufferToAdls(relativePath, Buffer.from(content, 'utf-8'), opts);
}

export interface ConnectionTestResult {
  ok: boolean;
  message: string;
  account?: string;
  filesystem?: string;
  containerExisted?: boolean;
}

/**
 * Verify a storage destination end to end: resolve credentials, reach the account,
 * ensure the container, and confirm WRITE access by creating and deleting a probe file.
 */
export async function testAdlsConnection(input: {
  storageProfile?: string;
  accountName?: string;
  filesystem?: string;
  managedIdentityClientId?: string;
}): Promise<ConnectionTestResult> {
  let profile: ResolvedProfile;
  if (input.accountName) {
    // Test the values from the form directly (managed identity), before saving.
    profile = {
      accountName: input.accountName,
      managedIdentityClientId: input.managedIdentityClientId,
      authTypeOverride: 'managedIdentity',
      filesystem: input.filesystem,
    };
  } else {
    profile = await resolveProfile(input.storageProfile);
  }

  const authType = describeAuth(profile);
  if (authType === 'none') {
    return { ok: false, message: 'Storage is not configured (no account or credentials).' };
  }
  const account = profile.accountName || extractAccountName(profile.connectionString);
  const filesystem = input.filesystem || profile.filesystem;
  if (!filesystem) {
    return { ok: false, message: 'No container/filesystem specified to test.', account };
  }

  try {
    const service = getServiceClient(profile);
    const fsClient = service.getFileSystemClient(filesystem);
    const existed = await fsClient.exists();
    if (!existed) {
      await fsClient.createIfNotExists();
    }
    // Confirm write access with a tiny probe file, then remove it.
    const probe = fsClient.getFileClient('.mapsmith-connection-test');
    const bytes = Buffer.from('ok', 'utf-8');
    await probe.create();
    await probe.append(bytes, 0, bytes.length);
    await probe.flush(bytes.length);
    await probe.delete();
    return {
      ok: true,
      message: existed
        ? `Connected to "${account}/${filesystem}" with write access (${authLabelText(authType)}).`
        : `Connected to "${account}". Container "${filesystem}" did not exist and was created. Write access confirmed.`,
      account,
      filesystem,
      containerExisted: existed,
    };
  } catch (err) {
    const raw = err instanceof Error ? err.message : String(err);
    let hint = raw;
    if (/AuthorizationPermissionMismatch|not authorized|403/i.test(raw)) {
      hint = `Reached the account but the identity lacks data access. Grant the App Service managed identity the "Storage Blob Data Contributor" role on "${account}". (${raw})`;
    } else if (/getaddrinfo|ENOTFOUND|account.*not.*exist|No such host/i.test(raw)) {
      hint = `Storage account "${account}" could not be reached. Check the account name (it must be ADLS Gen2 / hierarchical namespace). (${raw})`;
    } else if (/ManagedIdentityCredential|IMDS|managed identity/i.test(raw)) {
      hint = `Managed identity is not available here. This works when running on the App Service with a system-assigned identity enabled. (${raw})`;
    }
    return { ok: false, message: hint, account, filesystem };
  }
}

function authLabelText(t: AdlsAuthType): string {
  return t === 'managedIdentity' ? 'managed identity' : t;
}

function extractAccountName(connectionString?: string): string | undefined {
  if (!connectionString) return undefined;
  const m = connectionString.match(/AccountName=([^;]+)/i);
  return m?.[1];
}
