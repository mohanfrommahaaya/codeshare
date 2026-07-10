# Mahaaya Mapsmith — feature code

Intelligent file ingestion & mapping accelerator. A user connects a source file
(CSV/Excel) and a target schema, Mapsmith detects the structure, proposes
source→target column mappings (Azure OpenAI, with a name/type heuristic fallback),
lets the user adjust delimiters/lookups/transforms, saves the configuration, and
generates a **PySpark / Microsoft Fabric `.ipynb` notebook** (or runs the mapping)
that writes conformed output to ADLS Gen2.

Extracted from the Next.js 14 (App Router) app `mahaaya-design-center`. The `@/`
import alias maps to `src/`.

## Folder layout (drop into a Next.js 14 `src/` app)

```
src/app/accelerators/mahaaya-mapsmith/   UI (page.tsx = server, client.tsx = the app)
src/app/api/accelerators/mapsmith/       API routes (detect, suggest, validate,
                                         process, generate-pyspark, configs,
                                         schemas, storage-configs/profiles,
                                         lookups, schema-workbook, parse-schema)
src/lib/mapsmith/                         engine: detect, parser, ai-mapping,
                                         transforms, validate, assemble, engine,
                                         pyspark, workbook, target-schema, adls,
                                         parquet, persist, types
```

## Shared files included (so it compiles)

These are cross-cutting helpers Mapsmith imports; swap for your own equivalents if
you have them:

- `src/lib/db.ts` — Prisma client singleton
- `src/lib/auth.ts` — NextAuth options (routes are session-gated via `getServerSession`)
- `src/lib/azure-openai.ts` — Azure OpenAI client (`getAzureOpenAI`, deployment `gpt-4.1`)
- `src/lib/utils.ts` — `cn()` classname helper
- `src/lib/ssis-to-adf/access.ts` — access-control helper used by the API routes
- `src/lib/token-usage.ts` — optional AI token logging (`recordUsage`). If you don't
  want it, delete the `recordUsage(...)` call + import in `src/lib/mapsmith/ai-mapping.ts`
  and remove this file.
- `src/components/ui/*` — shadcn/ui primitives (badge, button, card, input, label, textarea)

## Prisma models

Add the models in `prisma/mapsmith-models.prisma` to your `schema.prisma`
(PostgreSQL): `MapperConfig`, `MapperConfigVersion`, `MapperStorageConfig`,
`MapperLookup`, `MapperTargetSchema`. Then `npx prisma generate` + migrate.

## npm dependencies

Runtime: `next`, `react`, `next-auth`, `@prisma/client`, `openai`,
`@azure/identity`, `@azure/storage-file-datalake`, `xlsx`, `iconv-lite`,
`lucide-react`. UI: `class-variance-authority`, `clsx`, `tailwind-merge`,
`@radix-ui/react-label` (for the shadcn components) + Tailwind CSS.
(Node built-ins used: `fs`, `os`, `path`.)

## Environment variables

```
DATABASE_URL=postgresql://...                     # Prisma
NEXTAUTH_URL / NEXTAUTH_SECRET                     # auth
AZURE_AD_CLIENT_ID / _CLIENT_SECRET / _TENANT_ID   # Entra sign-in (or replace auth.ts)

# Azure OpenAI (AI mapping; falls back to a heuristic if unset)
AZURE_OPENAI_ENDPOINT=
AZURE_OPENAI_API_KEY=

# ADLS Gen2 output store (default account). One auth method:
ADLS_FILESYSTEM=mapsmith-output
ADLS_BASE_PATH=conformed
ADLS_CONNECTION_STRING=            # or ADLS_ACCOUNT_NAME + ADLS_ACCOUNT_KEY / SAS / SP / managed identity
# Named per-provider profiles: ADLS_PROFILE_<NAME>_<SUFFIX> (see src/lib/mapsmith/adls.ts)
```

## Entry points

- UI: route `/accelerators/mahaaya-mapsmith`
- API base: `/api/accelerators/mapsmith/*`

All API routes require an authenticated session. Review `src/lib/ssis-to-adf/access.ts`
and `src/lib/auth.ts` and adapt to the target app's auth if different.
