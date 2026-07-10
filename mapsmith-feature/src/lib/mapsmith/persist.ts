/**
 * Mahaaya Mapsmith - configuration registry persistence (BR-060..BR-062, BR-071).
 * Wraps Prisma MapperConfig / MapperConfigVersion with versioning + audit fields.
 */
import prisma from '@/lib/db';
import type { Prisma, MapperFileType, MapperStatus } from '@prisma/client';
import type { FileMapperConfig, TargetSchema } from './types';

export function feedKey(feedIdentifier?: string | null): string {
  return (feedIdentifier ?? '').trim();
}

/** Persist a brand-new config or a new version of an existing provider+fileType+feed. */
export async function saveConfig(params: {
  providerName: string;
  fileType: MapperFileType;
  feedIdentifier?: string;
  targetSchemaName?: string;
  mapper: FileMapperConfig;
  userEmail?: string | null;
  note?: string;
  activate?: boolean;
}) {
  const feed = feedKey(params.feedIdentifier);
  const existing = await prisma.mapperConfig.findUnique({
    where: {
      providerName_fileType_feedIdentifier: {
        providerName: params.providerName,
        fileType: params.fileType,
        feedIdentifier: feed,
      },
    },
  });

  const status: MapperStatus = params.activate ? 'ACTIVE' : 'DRAFT';

  if (!existing) {
    const created = await prisma.mapperConfig.create({
      data: {
        providerName: params.providerName,
        fileType: params.fileType,
        feedIdentifier: feed,
        targetSchemaName: params.targetSchemaName,
        status,
        version: 1,
        fileMapperConfig: params.mapper as unknown as Prisma.InputJsonValue,
        createdBy: params.userEmail ?? null,
        modifiedBy: params.userEmail ?? null,
        versions: {
          create: {
            version: 1,
            fileMapperConfig: params.mapper as unknown as Prisma.InputJsonValue,
            note: params.note,
            createdBy: params.userEmail ?? null,
          },
        },
      },
    });
    return created;
  }

  const nextVersion = existing.version + 1;
  const mapperWithVersion = { ...params.mapper, version: String(nextVersion) };
  const updated = await prisma.mapperConfig.update({
    where: { id: existing.id },
    data: {
      targetSchemaName: params.targetSchemaName ?? existing.targetSchemaName,
      status,
      version: nextVersion,
      fileMapperConfig: mapperWithVersion as unknown as Prisma.InputJsonValue,
      modifiedBy: params.userEmail ?? null,
      versions: {
        create: {
          version: nextVersion,
          fileMapperConfig: mapperWithVersion as unknown as Prisma.InputJsonValue,
          note: params.note,
          createdBy: params.userEmail ?? null,
        },
      },
    },
  });
  return updated;
}

export async function listConfigs(filter?: { providerName?: string; status?: MapperStatus }) {
  return prisma.mapperConfig.findMany({
    where: {
      ...(filter?.providerName ? { providerName: { contains: filter.providerName, mode: 'insensitive' } } : {}),
      ...(filter?.status ? { status: filter.status } : {}),
    },
    orderBy: [{ providerName: 'asc' }, { updatedAt: 'desc' }],
    select: {
      id: true,
      providerName: true,
      fileType: true,
      feedIdentifier: true,
      targetSchemaName: true,
      status: true,
      version: true,
      lastValidationDt: true,
      lastProcessDt: true,
      createdBy: true,
      createdAt: true,
      updatedAt: true,
    },
  });
}

export async function getConfig(id: string) {
  return prisma.mapperConfig.findUnique({
    where: { id },
    include: { versions: { orderBy: { version: 'desc' } } },
  });
}

export async function setStatus(id: string, status: MapperStatus, userEmail?: string | null) {
  return prisma.mapperConfig.update({
    where: { id },
    data: { status, modifiedBy: userEmail ?? null },
  });
}

export async function deleteConfig(id: string) {
  return prisma.mapperConfig.delete({ where: { id } });
}

export async function touchValidation(id: string) {
  return prisma.mapperConfig.update({
    where: { id },
    data: { lastValidationDt: new Date() },
  });
}

export async function touchProcess(id: string) {
  return prisma.mapperConfig.update({
    where: { id },
    data: { lastProcessDt: new Date(), lastValidationDt: new Date() },
  });
}

// ---------------------------------------------------------------------------
// Target schema library: reusable target schemas (BR-020).
// ---------------------------------------------------------------------------

export async function listTargetSchemas() {
  return prisma.mapperTargetSchema.findMany({
    orderBy: [{ name: 'asc' }, { updatedAt: 'desc' }],
    select: {
      id: true,
      name: true,
      version: true,
      description: true,
      createdBy: true,
      createdAt: true,
      updatedAt: true,
    },
  });
}

export async function getTargetSchema(id: string) {
  return prisma.mapperTargetSchema.findUnique({ where: { id } });
}

/** Upsert a target schema into the library, keyed by name + version. */
export async function saveTargetSchema(params: {
  schema: TargetSchema;
  description?: string;
  userEmail?: string | null;
}) {
  const name = params.schema.name?.trim() || 'TargetSchema';
  const version = (params.schema.version ?? '').trim();
  const columns = params.schema.columns as unknown as Prisma.InputJsonValue;
  return prisma.mapperTargetSchema.upsert({
    where: { name_version: { name, version } },
    update: {
      columns,
      description: params.description,
    },
    create: {
      name,
      version,
      description: params.description,
      columns,
      createdBy: params.userEmail ?? null,
    },
  });
}

export async function deleteTargetSchema(id: string) {
  return prisma.mapperTargetSchema.delete({ where: { id } });
}

// ---------------------------------------------------------------------------
// Lookup / reference datasets (stored separately, joined at runtime).
// ---------------------------------------------------------------------------

export async function listLookups() {
  return prisma.mapperLookup.findMany({
    orderBy: [{ name: 'asc' }],
    select: { id: true, name: true, workbook: true, columns: true, rowCount: true, updatedAt: true },
  });
}

export async function getLookup(id: string) {
  return prisma.mapperLookup.findUnique({ where: { id } });
}

export async function getLookupByName(name: string) {
  return prisma.mapperLookup.findUnique({ where: { name } });
}

export async function saveLookup(params: {
  name: string;
  columns: string[];
  rows: string[][];
  rowCount?: number;
  workbook?: string;
  description?: string;
  userEmail?: string | null;
}) {
  const name = params.name.trim();
  const columns = params.columns as unknown as Prisma.InputJsonValue;
  const rows = params.rows as unknown as Prisma.InputJsonValue;
  const rowCount = params.rowCount ?? params.rows.length;
  return prisma.mapperLookup.upsert({
    where: { name },
    update: { columns, rows, rowCount, workbook: params.workbook, description: params.description },
    create: {
      name,
      columns,
      rows,
      rowCount,
      workbook: params.workbook,
      description: params.description,
      createdBy: params.userEmail ?? null,
    },
  });
}

export async function deleteLookup(id: string) {
  return prisma.mapperLookup.delete({ where: { id } });
}

// ---------------------------------------------------------------------------
// In-app storage destinations (managed identity only, no secrets stored).
// ---------------------------------------------------------------------------

export function storageConfigKey(name?: string | null): string {
  return (name ?? '').trim();
}

export async function listStorageConfigs() {
  return prisma.mapperStorageConfig.findMany({ orderBy: { name: 'asc' } });
}

export async function getStorageConfig(name: string) {
  return prisma.mapperStorageConfig.findUnique({ where: { name: storageConfigKey(name) } });
}

export async function saveStorageConfig(params: {
  name?: string;
  accountName: string;
  filesystem?: string;
  basePath?: string;
  managedIdentityClientId?: string;
  userEmail?: string | null;
}) {
  const name = storageConfigKey(params.name);
  return prisma.mapperStorageConfig.upsert({
    where: { name },
    update: {
      accountName: params.accountName,
      filesystem: params.filesystem || null,
      basePath: params.basePath || null,
      managedIdentityClientId: params.managedIdentityClientId || null,
    },
    create: {
      name,
      accountName: params.accountName,
      filesystem: params.filesystem || null,
      basePath: params.basePath || null,
      managedIdentityClientId: params.managedIdentityClientId || null,
      createdBy: params.userEmail ?? null,
    },
  });
}

export async function deleteStorageConfig(id: string) {
  return prisma.mapperStorageConfig.delete({ where: { id } });
}
