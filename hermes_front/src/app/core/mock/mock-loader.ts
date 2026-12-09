import type {
  CellValue,
  DatasetDescriptor,
  DbTable,
  Sheet,
  WorkbookSummary,
} from '../../loader/models/sources.model';
import { MOCK_TODAY } from './fixtures';
import { MockRoute, fail, reply } from './mock-types';

/** Mock routes owned by the loader area. Shapes follow hermes_back/app/schemas/{sources,workbooks,datasets}.py. */

// ---------------------------------------------------------------------------
// Demo workbook: accounting referential (fictional entities and people)
// ---------------------------------------------------------------------------
const PERIMETERS: Sheet = {
  nom: 'Perimeters',
  rows: [
    ['Consolidation perimeters — November 2026', '', '', '', '', ''],
    ['Source: group referential', '', '', '', 'Export 02/12/2026 07:40', ''],
    ['Entity code', 'Entity', 'Perimeter', 'Method', 'Currency', 'Status'],
    ['FR001', 'Northbridge Bank SA', 'CIB', 'IG', 'EUR', 'Active'],
    ['FR014', 'Northbridge Securities Paris', 'CIB', 'IG', 'EUR', 'Active'],
    ['UK002', 'Northbridge London Branch', 'CIB', 'IG', 'GBP', 'Active'],
    ['US003', 'Northbridge Capital Markets Inc.', 'CIB', 'IG', 'USD', 'Active'],
    ['DE021', 'Lindenhof Asset Services GmbH', 'AM', 'IP', 'EUR', 'Active'],
    ['LU007', 'Northbridge Fund Admin Lux', 'AM', 'IG', 'EUR', 'Active'],
    ['JP004', 'Northbridge Tokyo Branch', 'CIB', 'IG', 'JPY', 'Active'],
    ['HK009', 'Northbridge Asia Ltd', 'CIB', 'IG', 'HKD', 'In review'],
    ['CH011', 'Northbridge Private Bank (Suisse)', 'WM', 'IG', 'CHF', 'Active'],
    ['FR030', 'Quai Ouest Immobilier SCI', 'RE', 'ME', 'EUR', 'Exiting'],
    ['SG006', 'Northbridge Singapore Branch', 'CIB', 'IG', 'SGD', 'Active'],
    ['IT012', 'Banca Corvo SpA', 'RB', 'IP', 'EUR', 'Active'],
  ],
};

const BOOK_MANAGERS: Sheet = {
  nom: 'Book managers',
  rows: [
    ['Book manager sections — eMatch extract', '', '', '', '', '', ''],
    ['', '', '', '', '', '', ''],
    ['Section', 'Sub-section', 'Book', 'Service', 'Unit manager', 'Section manager', 'FDI'],
    ['SEC-RATES-EUR', 'RATES-EUR-SWAP', 'MAT-RATES', 'HP', 'L. Bernard', 'M. Petit', 'Y'],
    ['SEC-RATES-EUR', 'RATES-EUR-BOND', 'MAT-RATES', 'HP', 'L. Bernard', 'M. Petit', 'Y'],
    ['SEC-RATES-USD', 'RATES-USD-SWAP', 'MAT-RATES', 'HP', 'S. Okafor', 'M. Petit', 'Y'],
    ['SEC-FX-SPOT', 'FX-SPOT-G10', 'MAT-FX', 'CMF', 'N. Benali', 'H. Tanaka', 'N'],
    ['SEC-FX-SPOT', 'FX-SPOT-EM', 'MAT-FX', 'CMF', 'N. Benali', '', 'N'],
    ['SEC-FX-FWD', 'FX-FWD-G10', 'MAT-FX', 'CMFR', 'I. Moreau', 'H. Tanaka', 'N'],
    ['SEC-EQ-CASH', 'EQ-CASH-EU', 'MAT-EQ', 'CMF', 'C. Durand', 'A. Lefèvre', 'Y'],
    ['SEC-EQ-DERIV', 'EQ-DERIV-OTC', 'MAT-EQ', 'CMFR', 'C. Durand', 'A. Lefèvre', 'Y'],
    ['SEC-ALM-BS', 'ALM-BS-LIQ', 'EMATCH-01', 'PnL-BS-ALM', 'P. Garnier', 'R. Nguyen', 'N'],
    ['SEC-ALM-BS', 'ALM-BS-HEDGE', 'EMATCH-01', 'PnL-BS-ALM', 'P. Garnier', 'R. Nguyen', 'N'],
    ['SEC-CREDIT', 'CREDIT-CDS', 'MAT-CREDIT', 'HP', 'S. Okafor', 'M. Petit', 'Y'],
    ['SEC-CREDIT', 'CREDIT-LOANS', 'MAT-CREDIT', 'HP', 'S. Okafor', 'M. Petit', 'Y'],
    ['SEC-COMMO', 'COMMO-METALS', 'MAT-COMMO', 'CMF', 'I. Moreau', 'H. Tanaka', 'N'],
    ['SEC-TREASURY', 'TREAS-REPO', 'EMATCH-01', 'PnL-BS-TRE', 'P. Garnier', 'R. Nguyen', 'N'],
  ],
};

const FX_RATES: Sheet = {
  nom: 'FX rates',
  rows: [
    ['FX rates vs EUR — month end', '', '', ''],
    ['', '', '', ''],
    ['Currency', 'Closing rate', 'Average rate', 'Rate date'],
    ['EUR', 1, 1, '2026-11-30'],
    ['USD', 1.0562, 1.0618, '2026-11-30'],
    ['GBP', 0.8341, 0.8367, '2026-11-30'],
    ['JPY', 161.92, 160.47, '2026-11-30'],
    ['CHF', 0.9387, 0.9412, '2026-11-30'],
    ['HKD', 8.2214, 8.2671, '2026-11-30'],
    ['SGD', 1.4183, 1.4209, '2026-11-30'],
    ['CAD', 1.4761, 1.4703, '2026-11-30'],
    ['AUD', 1.6248, 1.6302, '2026-11-30'],
    ['CNY', 7.6455, 7.6791, '2026-11-30'],
  ],
};

const NOTES: Sheet = {
  nom: 'Notes',
  rows: [['Ranges are detected automatically; check them before validating a dataset.'], [''], ['Prepared by: Finance controls']],
};

const DEMO_SHEETS: Sheet[] = [PERIMETERS, BOOK_MANAGERS, FX_RATES, NOTES];

/** Same convention as the back end: header = first row with ≥ 3 filled cells, then contiguous rows. */
function detectRange(rows: CellValue[][]): string | null {
  const filled = (r: CellValue[] | undefined) => (r ?? []).filter((v) => v !== '').length;
  const head = rows.findIndex((r) => filled(r) >= 3);
  if (head < 0) return null;
  let end = head;
  while (end + 1 < rows.length && filled(rows[end + 1]) > 0) end++;
  const width = rows[head].reduce<number>((w, v, i) => (v !== '' ? i + 1 : w), 0);
  return `A${head + 1}:${String.fromCharCode(64 + width)}${end + 1}`;
}

function detection(sheets: Sheet[]): Record<string, string> {
  const out: Record<string, string> = {};
  for (const s of sheets) {
    const r = detectRange(s.rows);
    if (r) out[s.nom] = r;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Demo database
// ---------------------------------------------------------------------------
const TABLES: DbTable[] = [
  {
    nom: 'ecritures',
    lignes: 48213,
    cols: [
      { nom: 'id', type: 'INTEGER', cle: 'pk' },
      { nom: 'date_compta', type: 'DATE' },
      { nom: 'piece', type: 'TEXT' },
      { nom: 'compte', type: 'TEXT' },
      { nom: 'libelle', type: 'TEXT' },
      { nom: 'book', type: 'TEXT' },
      { nom: 'devise', type: 'TEXT' },
      { nom: 'debit', type: 'REAL' },
      { nom: 'credit', type: 'REAL' },
      { nom: 'perimetre', type: 'TEXT' },
    ],
  },
  {
    nom: 'comptes',
    lignes: 312,
    cols: [
      { nom: 'numero', type: 'TEXT', cle: 'pk' },
      { nom: 'intitule', type: 'TEXT' },
      { nom: 'classe', type: 'TEXT' },
      { nom: 'devise_pivot', type: 'TEXT' },
    ],
  },
  {
    nom: 'sections',
    lignes: 186,
    cols: [
      { nom: 'code', type: 'TEXT', cle: 'pk' },
      { nom: 'sous_section', type: 'TEXT' },
      { nom: 'service', type: 'TEXT' },
      { nom: 'unit_manager', type: 'TEXT' },
      { nom: 'section_manager', type: 'TEXT' },
      { nom: 'fdi', type: 'TEXT' },
    ],
  },
  {
    nom: 'perimetres',
    lignes: 12,
    cols: [
      { nom: 'code', type: 'TEXT', cle: 'pk' },
      { nom: 'libelle', type: 'TEXT' },
      { nom: 'methode', type: 'TEXT' },
      { nom: 'devise', type: 'TEXT' },
    ],
  },
  {
    nom: 'taux_change',
    lignes: 24,
    cols: [
      { nom: 'devise', type: 'TEXT', cle: 'pk' },
      { nom: 'date_cours', type: 'DATE' },
      { nom: 'cours_cloture', type: 'REAL' },
      { nom: 'cours_moyen', type: 'REAL' },
    ],
  },
];

const ACCOUNTS: [string, string, string][] = [
  ['3010000', 'Trading securities', 'EUR'],
  ['3741100', 'Interest rate derivatives — assets', 'EUR'],
  ['3741200', 'FX derivatives — assets', 'USD'],
  ['4011000', 'Counterparties — margin calls', 'EUR'],
  ['4670000', 'Accruals', 'EUR'],
  ['6611000', 'Interest expense', 'EUR'],
  ['7021000', 'Net banking income — trading', 'EUR'],
  ['7681000', 'Other financial income', 'USD'],
];

const TABLE_ROWS: Record<string, CellValue[][]> = {
  ecritures: Array.from({ length: 24 }, (_, i) => {
    const a = ACCOUNTS[(i * 5) % ACCOUNTS.length];
    const amount = Math.round(((i * 7919) % 4_800_000) + 12_000) + (i % 3) * 0.25;
    const debit = i % 2 === 0;
    return [
      240500 + i,
      `2026-11-${String(2 + ((i * 3) % 27)).padStart(2, '0')}`,
      `JV${240500 + i}`,
      a[0],
      ['Daily MTM valuation', 'Initial margin call', 'Accrued coupon — IRS', 'FX position revaluation'][i % 4],
      ['MAT-RATES', 'MAT-FX', 'MAT-EQ', 'EMATCH-01'][i % 4],
      a[2],
      debit ? amount : 0,
      debit ? 0 : amount,
      i % 5 === 4 ? 'AM' : 'CIB',
    ];
  }),
  comptes: ACCOUNTS.map(([n, label, cur]) => [n, label, n[0], cur]),
  sections: BOOK_MANAGERS.rows.slice(3).map((r) => [r[0], r[1], r[3], r[4], r[5], r[6] === 'Y' ? 'Oui' : 'Non']),
  perimetres: PERIMETERS.rows.slice(3).map((r) => [r[0], r[1], r[3], r[4]]),
  taux_change: FX_RATES.rows.slice(3).map((r) => [r[0], r[3], r[1], r[2]]),
};

const DEFAULT_SQL = `SELECT  e.compte,
        c.intitule,
        SUM(e.debit)  AS total_debit,
        SUM(e.credit) AS total_credit,
        SUM(e.debit) - SUM(e.credit) AS solde
FROM    ecritures e
JOIN    comptes  c ON c.numero = e.compte
WHERE   e.perimetre = 'CIB'
  AND   e.date_compta BETWEEN '2026-11-01' AND '2026-11-30'
GROUP BY e.compte, c.intitule
ORDER BY ABS(solde) DESC;`;

/** /sql/execute ignores the SQL by design (demo data only), like the back end. */
const DEMO_RESULT = {
  colonnes: [
    { nom: 'compte', type: 'TEXT' },
    { nom: 'intitule', type: 'TEXT' },
    { nom: 'total_debit', type: 'REAL' },
    { nom: 'total_credit', type: 'REAL' },
    { nom: 'solde', type: 'REAL' },
  ],
  lignes: [
    ['3010000', 'Trading securities', 24180900.5, 5748000.0, 18432900.5],
    ['7021000', 'Net banking income — trading', 1320440.0, 10363550.0, -9043110.0],
    ['3741100', 'Interest rate derivatives — assets', 9012300.0, 1291800.0, 7720500.0],
    ['3741200', 'FX derivatives — assets', 5102440.3, 643320.0, 4459120.3],
    ['6611000', 'Interest expense', 1208300.0, 0.0, 1208300.0],
    ['4011000', 'Counterparties — margin calls', 1502430.0, 512000.0, 990430.0],
    ['7681000', 'Other financial income', 41205.0, 374110.0, -332905.0],
    ['4670000', 'Accruals', 290220.0, 145000.0, 145220.0],
  ],
  duree_ms: 38,
};

// ---------------------------------------------------------------------------
// Page-lifetime stores
// ---------------------------------------------------------------------------
const workbooks = new Map<string, WorkbookSummary>();
const databases = new Map<string, { id: string; fichier: string; taille: string; uploaded_at: string }>();
const descriptors: DatasetDescriptor[] = [];
let seq = 0;

const now = () => new Date(MOCK_TODAY.getTime() + seq * 1000).toISOString();

function taille(bytes: number): string {
  if (bytes < 1024) return `${bytes} o`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} Ko`;
  return `${(bytes / (1024 * 1024)).toFixed(1).replace('.', ',')} Mo`;
}

function filesOf(body: unknown, field: string): File[] {
  return body instanceof FormData ? body.getAll(field).filter((f): f is File => f instanceof File) : [];
}

function globMatch(pattern: string, name: string): boolean {
  const body = [...pattern]
    .map((ch) => (ch === '*' ? '.*' : ch === '?' ? '.' : ch.replace(/[.+^${}()|[\]\\]/g, '\\$&')))
    .join('');
  return new RegExp(`^${body}$`, 'is').test(name);
}

const A1 = /^([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})$/;
const colIndex = (l: string) => [...l].reduce((a, ch) => a * 26 + ch.charCodeAt(0) - 64, 0) - 1;
const colLetter = (i: number) => String.fromCharCode(65 + (i % 26));

/** Read-only query against the demo tables; refusals carry the back end's reasons (422). */
function runQuery(sql: string) {
  const text = sql.replace(/--[^\n]*/g, '').replace(/\/\*[\s\S]*?\*\//g, '').trim().replace(/;\s*$/, '');
  if (!text) return fail(422, 'Requête vide.');
  if (text.includes(';')) return fail(422, 'Une seule instruction est acceptée — les requêtes multiples sont refusées.');
  if (!/^(select|with)\b/i.test(text)) return fail(422, 'Seules les requêtes de lecture (SELECT, WITH) sont autorisées.');
  const tableName = /\bfrom\s+["`[]?(\w+)/i.exec(text)?.[1]?.toLowerCase();
  const table = TABLES.find((t) => t.nom === tableName);
  if (!table) return fail(422, `Erreur SQL : no such table: ${tableName ?? '?'}`);
  const selectList = /^select\s+(?:distinct\s+)?([\s\S]+?)\s+from\b/i.exec(text)?.[1] ?? '*';
  const wanted = selectList
    .split(',')
    .map((c) => c.trim().split(/\s+as\s+|\s+/i)[0].replace(/^\w+\./, '').toLowerCase());
  const indexes = wanted.includes('*')
    ? table.cols.map((_, i) => i)
    : wanted.map((w) => table.cols.findIndex((c) => c.nom === w)).filter((i) => i >= 0);
  if (!indexes.length) return fail(422, `Erreur SQL : no such column: ${wanted[0]}`);
  const limit = Number(/\blimit\s+(\d+)/i.exec(text)?.[1] ?? 1000);
  const rows = TABLE_ROWS[table.nom].slice(0, limit);
  return {
    colonnes: indexes.map((i) => ({ nom: table.cols[i].nom, type: table.cols[i].type })),
    lignes: rows.map((r) => indexes.map((i) => r[i])),
    duree_ms: 4 + rows.length,
    tronque: false,
  };
}

function applyAll(d: DatasetDescriptor) {
  const matching = [...workbooks.values()].filter((w) => globMatch(d.filename_pattern, w.fichier));
  if (matching.length && d.source !== 'excel') return fail(422, "Seuls les descripteurs Excel s'appliquent à un classeur.");
  const m = A1.exec(d.cell_range ?? '');
  const sheet = DEMO_SHEETS.find((s) => s.nom === d.sheet_name);
  const rows: CellValue[][] = [];
  const sources: { filename: string; rows: number }[] = [];
  for (const w of matching) {
    if (!sheet || !m) return fail(422, `La feuille « ${d.sheet_name} » est absente de « ${w.fichier} ».`);
    const [r0, c0, r1, c1] = [Number(m[2]) - 1, colIndex(m[1]), Number(m[4]) - 1, colIndex(m[3])];
    const header = Array.from({ length: c1 - c0 + 1 }, (_, i) => {
      const v = sheet.rows[r0]?.[c0 + i] ?? '';
      return v === '' ? colLetter(c0 + i) : String(v);
    });
    const expected = d.cols.map((c) => c.name);
    if (expected.length && expected.join('|') !== header.join('|')) {
      return fail(422, `L'en-tête de « ${w.fichier} » ne correspond plus au descripteur « ${d.name} ».`);
    }
    const extracted: CellValue[][] = [];
    for (let r = r0 + 1; r <= Math.min(r1, sheet.rows.length - 1); r++) {
      extracted.push(Array.from({ length: c1 - c0 + 1 }, (_, i) => sheet.rows[r]?.[c0 + i] ?? ''));
    }
    rows.push(...extracted);
    sources.push({ filename: w.fichier, rows: extracted.length });
  }
  return { descriptor_id: d.id, name: d.name, cols: d.cols, mapping: d.mapping, rows, sources };
}

function validateDescriptor(b: Partial<DatasetDescriptor> | null): string | null {
  if (!b || typeof b.name !== 'string' || !b.name.trim()) return 'name : champ requis.';
  if (typeof b.filename_pattern !== 'string' || !b.filename_pattern.trim()) return 'filename_pattern : champ requis.';
  if (b.source !== 'excel' && b.source !== 'db') return `Source inconnue : ${JSON.stringify(b.source)}. Attendu ('excel', 'db').`;
  if (b.source === 'excel') {
    if (!b.sheet_name) return 'Un descripteur Excel doit nommer sa feuille.';
    if (!b.cell_range) return 'Un descripteur Excel doit porter une plage de cellules.';
    if (!A1.test(b.cell_range)) return `Plage de cellules illisible : '${b.cell_range}'.`;
  } else if (!b.sql) {
    return 'Un descripteur de base doit porter une requête SQL.';
  }
  if (descriptors.some((d) => d.name === b.name)) return `Le nom « ${b.name} » est déjà utilisé.`;
  return null;
}

export const loaderMocks: MockRoute[] = [
  // ---- Demo source ----
  {
    method: 'GET',
    path: /^\/workbook$/,
    handle: () => ({ fichier: 'Referential_Northbridge_2026-11.xlsx', taille: '312 Ko', feuilles: DEMO_SHEETS }),
  },
  { method: 'GET', path: /^\/detection$/, handle: () => detection(DEMO_SHEETS) },
  {
    method: 'GET',
    path: /^\/database$/,
    handle: () => ({ fichier: 'referential_northbridge.sqlite', taille: '1,9 Mo', tables: TABLES }),
  },
  { method: 'GET', path: /^\/sql\/default$/, handle: () => ({ sql: DEFAULT_SQL }) },
  { method: 'POST', path: /^\/sql\/execute$/, handle: () => DEMO_RESULT },

  // ---- Uploaded workbooks ----
  {
    method: 'POST',
    path: /^\/workbooks\/batch$/,
    handle: ({ body }) => {
      const files = filesOf(body, 'files');
      if (files.length > 50) return fail(422, `${files.length} fichiers reçus, maximum 50 par lot.`);
      const acceptes: WorkbookSummary[] = [];
      const refuses: { fichier: string; motif: string }[] = [];
      for (const f of files) {
        if (!/\.(xlsx|xlsm)$/i.test(f.name)) refuses.push({ fichier: f.name, motif: 'Format non supporté (.xlsx, .xlsm).' });
        else if (f.size === 0) refuses.push({ fichier: f.name, motif: "Le fichier est vide : ce n'est pas un classeur Excel lisible." });
        else {
          seq++;
          const w: WorkbookSummary = {
            id: `wb-${seq}`,
            fichier: f.name,
            taille: taille(f.size),
            feuilles: DEMO_SHEETS.map((s) => s.nom),
            uploaded_at: now(),
          };
          workbooks.set(w.id, w);
          acceptes.push(w);
        }
      }
      return reply(207, { acceptes, refuses });
    },
  },
  {
    method: 'GET',
    path: /^\/workbooks\/([^/]+)\/detection$/,
    handle: ({ params: [id] }) => (workbooks.has(id) ? detection(DEMO_SHEETS) : fail(404, 'Classeur introuvable.')),
  },
  {
    method: 'GET',
    path: /^\/workbooks\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const w = workbooks.get(id);
      return w ? { id: w.id, fichier: w.fichier, taille: w.taille, feuilles: DEMO_SHEETS } : fail(404, 'Classeur introuvable.');
    },
  },

  // ---- Uploaded databases ----
  {
    method: 'POST',
    path: /^\/databases$/,
    handle: ({ body }) => {
      const f = filesOf(body, 'file')[0];
      if (!f) return fail(422, 'file : champ requis.');
      if (!/\.(sqlite|sqlite3|db)$/i.test(f.name)) {
        return fail(422, `Format non supporté : seuls .sqlite, .sqlite3 et .db sont acceptés (${f.name}).`);
      }
      seq++;
      const d = { id: `db-${seq}`, fichier: f.name, taille: taille(f.size), uploaded_at: now() };
      databases.set(d.id, d);
      return reply(201, { ...d, tables: TABLES.map((t) => t.nom) });
    },
  },
  {
    method: 'GET',
    path: /^\/databases\/([^/]+)$/,
    handle: ({ params: [id] }) => {
      const d = databases.get(id);
      return d ? { id: d.id, fichier: d.fichier, taille: d.taille, tables: TABLES } : fail(404, 'Base introuvable.');
    },
  },
  {
    method: 'POST',
    path: /^\/databases\/([^/]+)\/query$/,
    handle: ({ params: [id], body }) => {
      if (!databases.has(id)) return fail(404, 'Base introuvable.');
      const sql = (body as { sql?: unknown } | null)?.sql;
      return runQuery(typeof sql === 'string' ? sql : '');
    },
  },

  // ---- Dataset descriptors ----
  {
    method: 'POST',
    path: /^\/datasets$/,
    handle: ({ body }) => {
      const b = body as Partial<DatasetDescriptor> | null;
      const error = validateDescriptor(b);
      if (error || !b) return fail(422, error);
      seq++;
      const d: DatasetDescriptor = {
        id: `dd-${seq}`,
        name: b.name!,
        source: b.source!,
        filename_pattern: b.filename_pattern!,
        sheet_name: b.sheet_name ?? null,
        cell_range: b.cell_range ?? null,
        sql: b.sql ?? null,
        cols: b.cols ?? [],
        mapping: b.mapping ?? {},
        created_at: now(),
        updated_at: now(),
      };
      descriptors.unshift(d);
      return reply(201, d);
    },
  },
  {
    method: 'GET',
    path: /^\/datasets$/,
    handle: ({ query }) => {
      const filename = query.get('filename');
      return filename ? descriptors.filter((d) => globMatch(d.filename_pattern, filename)) : descriptors;
    },
  },
  {
    method: 'POST',
    path: /^\/datasets\/([^/]+)\/apply-all$/,
    handle: ({ params: [id] }) => {
      const d = descriptors.find((x) => x.id === id);
      return d ? applyAll(d) : fail(404, 'Descripteur introuvable.');
    },
  },
];
