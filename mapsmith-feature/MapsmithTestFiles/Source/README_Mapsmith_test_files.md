# Mahaaya Mapsmith — Sample Test Files (Employer Services)

A test pack for an **employer-services** use case: five "providers" (employers / payroll vendors) submit the **same** 401(k) contribution + census data, each in a different format and shape. Use them to exercise Mapsmith's structure detection, intelligent mapping, transformation suggestions, and the accept/reject/correct review flow.

All SSNs use the `900-xx-xxxx` range, which is never issued — safe synthetic data.

---

## Canonical Target Schema

Map every source file to this structure.

| Target Column | Type | Required | Format / Allowed Values |
|---|---|---|---|
| EmployeeId | string | Yes | e.g., `E1001` |
| SSN | string | Yes | `###-##-####` |
| FirstName | string | Yes | |
| LastName | string | Yes | |
| DateOfBirth | date | Yes | `yyyy-MM-dd` |
| HireDate | date | Yes | `yyyy-MM-dd` |
| AnnualCompensation | decimal | Yes | 2 dp, no separators |
| PreTaxContribution | decimal | Yes | 2 dp |
| RothContribution | decimal | Yes | 2 dp |
| EmployerMatch | decimal | Yes | 2 dp |
| PayPeriodEndDate | date | Yes | `yyyy-MM-dd` |
| PlanId | string | Yes | `PLN100`, `PLN200` |
| EmploymentStatus | string | Yes | `Active`, `Terminated`, `Leave` |

---

## File Inventory

| # | Provider | Format | File |
|---|---|---|---|
| 1 | Acme Manufacturing | CSV (comma, header) | `acme_manufacturing_contributions.csv` |
| 2 | Globex Payroll Services | Tab-delimited TXT (header) | `globex_payroll_contributions.txt` |
| 3 | Initech Corp | Fixed-width TXT (no header) | `initech_corp_contributions.txt` |
| 4 | Umbrella Benefits Admin | Pipe-delimited TXT (header + trailer) | `umbrella_benefits_contributions.txt` |
| 5 | Soylent HR | Excel XLSX (offset header, 2 sheets) | `soylent_hr_census.xlsx` |

Each file contains the same 8 employees, including one `Leave` (E1004) and one `Terminated` (E1007) for status-mapping tests.

---

## What each file is designed to test

**1. Acme — CSV.** The "easy" baseline. Header names are close but not identical (`EmpID`, `First Name`, `DOB`, `Pre-Tax 401k`). SSN already dashed; dates `MM/DD/YYYY`; comp is a plain integer with no decimals; plan already `PLN###`; status spelled out. *Tests: delimiter + header detection, light name fuzzing, date reformatting.*

**2. Globex — Tab-delimited.** Same data, different vocabulary and order: `SocialSecurityNo`, `EmployeeNumber`, name fields swapped (Last before First). SSN is 9 digits **no dashes**; dates `YYYYMMDD`; comp carries **thousands separators** (`92,000.00`); `EmployeeNumber` drops the `E` prefix (`1001`); `PlanCode` is bare (`100`); status is single-char `A/T/L`. *Tests: tab detection, synonym matching, SSN normalization, numeric parsing with separators, ID prefixing, plan-code → PlanId remap, status value remap.*

**3. Initech — Fixed-width, no header.** Classic legacy layout, no delimiters and no header row, so column boundaries must be supplied (see copybook). Dates `MMDDYYYY`; money fields are **implied-decimal cents**, zero-padded to 11 (e.g., `00009200000` = 92000.00). *Tests: fixed-width boundary configuration, headerless detection, MMDDYYYY parsing, implied-decimal (÷100) transformation, trim of space-padded text.*

**4. Umbrella — Pipe-delimited, header + trailer.** Pipe delimiter; a **trailer record** (`TRAILER|8|END OF FILE`) must be skipped. `EmployeeName` is a **combined `Last, First`** field that must be split into two target columns. ISO dates. `ActiveFlag` is only `Y/N`, which can't fully express `Leave` — a deliberate **data-quality gap** to surface in review (N maps ambiguously to Terminated *or* Leave). *Tests: pipe detection, trailing-row skip, field split transformation, boolean-flag → status mapping, and flagging lossy/ambiguous source data.*

**5. Soylent — Excel.** Multi-sheet workbook; data is on the `Contributions` tab while a `ReadMe` tab must be ignored. A title row + blank row sit above the header, so the **header is on row 3** (leading rows must be skipped). Dates are **real Excel date values**, not text; plan identifier uses a different format (`PLN-100`); status uses `On Leave` instead of `Leave`. *Tests: sheet selection, leading-row skip / header detection, native Excel date handling, plan-format normalization, status synonym mapping.*

---

## Fixed-Width Copybook — Initech (`initech_corp_contributions.txt`)

Record length: **127**. No header. Positions are 1-indexed and inclusive.

| Field | Start | Length | Notes |
|---|---|---|---|
| SSN | 1 | 9 | digits only, no dashes |
| EmployeeId | 10 | 8 | left-justified, space-padded |
| LastName | 18 | 20 | left-justified, space-padded |
| FirstName | 38 | 15 | left-justified, space-padded |
| DateOfBirth | 53 | 8 | `MMDDYYYY` |
| HireDate | 61 | 8 | `MMDDYYYY` |
| AnnualCompensation | 69 | 11 | implied 2 decimals (value ÷ 100) |
| PreTaxContribution | 80 | 11 | implied 2 decimals |
| RothContribution | 91 | 11 | implied 2 decimals |
| EmployerMatch | 102 | 11 | implied 2 decimals |
| PayPeriodEndDate | 113 | 8 | `MMDDYYYY` |
| PlanId | 121 | 6 | e.g., `PLN100` |
| EmploymentStatus | 127 | 1 | `A`=Active, `T`=Terminated, `L`=Leave |

---

## Coverage Matrix

| Capability | Acme | Globex | Initech | Umbrella | Soylent |
|---|:--:|:--:|:--:|:--:|:--:|
| Delimiter / format detection | ✓ | ✓ | ✓ | ✓ | ✓ |
| Header detection / offset | – | – | n/a | – | ✓✓ |
| Headerless + fixed-width boundaries | | | ✓ | | |
| Column-name synonym matching | ✓ | ✓✓ | ✓ | ✓✓ | ✓✓ |
| SSN normalization (dashes) | | ✓ | ✓ | | |
| Date reformatting | ✓ | ✓ | ✓ | ✓ | ✓ (native) |
| Numeric parse (separators / implied decimals) | | ✓ | ✓✓ | | |
| ID normalization (prefix) | | ✓ | | ✓ | |
| Plan-code → PlanId remap | | ✓ | | ✓ | ✓ |
| Status value remap | | ✓ | ✓ | ✓ | ✓ |
| Field split (combined name) | | | | ✓ | |
| Trailer / footer skip | | | | ✓ | |
| Sheet selection (multi-tab) | | | | | ✓ |
| Lossy-source / data-quality flag | | | | ✓ | |

✓ = exercised, ✓✓ = primary stress point.
