import { Injectable } from '@angular/core';
import { CellRange, CellValue, DatasetColumn } from '../models/sources.model';

const A1_RANGE = /^([A-Z]{1,3})(\d{1,7}):([A-Z]{1,3})(\d{1,7})$/;

/** Pure A1-range helpers (no state). */
@Injectable({ providedIn: 'root' })
export class RangeService {
  /** 0 → A, 25 → Z, 26 → AA. */
  colLetter(index: number): string {
    let s = '';
    for (let n = index + 1; n > 0; n = Math.floor((n - 1) / 26)) {
      s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
    }
    return s;
  }

  /** A → 0, AA → 26. */
  colIndex(letters: string): number {
    return [...letters.toUpperCase()].reduce((acc, ch) => acc * 26 + ch.charCodeAt(0) - 64, 0) - 1;
  }

  normalize(r: CellRange): CellRange {
    return {
      r0: Math.min(r.r0, r.r1),
      c0: Math.min(r.c0, r.c1),
      r1: Math.max(r.r0, r.r1),
      c1: Math.max(r.c0, r.c1),
    };
  }

  /** 'B4:H42' → 0-based range; null if malformed (same grammar as the back end). */
  parseRange(text: string | null | undefined): CellRange | null {
    const m = A1_RANGE.exec((text ?? '').trim().toUpperCase());
    if (!m) return null;
    const r0 = Number(m[2]) - 1;
    const r1 = Number(m[4]) - 1;
    if (r0 < 0 || r1 < 0) return null;
    return this.normalize({ r0, c0: this.colIndex(m[1]), r1, c1: this.colIndex(m[3]) });
  }

  formatRange(r: CellRange): string {
    return `${this.colLetter(r.c0)}${r.r0 + 1}:${this.colLetter(r.c1)}${r.r1 + 1}`;
  }

  contains(r: CellRange, row: number, col: number): boolean {
    return row >= r.r0 && row <= r.r1 && col >= r.c0 && col <= r.c1;
  }

  /** 'Book managers (FDI)' → 'book_managers_fdi'. */
  slug(text: string): string {
    return text
      .normalize('NFD')
      .replace(/[̀-ͯ]/g, '')
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, '_')
      .replace(/^_+|_+$/g, '');
  }

  /** Grid display text: numbers localized (max 2 decimals), empty → ''. */
  formatCell(value: CellValue | null | undefined, lang = 'en'): string {
    if (value === null || value === undefined || value === '') return '';
    if (typeof value === 'number') return value.toLocaleString(lang, { maximumFractionDigits: 2 });
    return value;
  }

  /**
   * First row of the range = header (empty header → column letter, as the back end reads it),
   * following rows = data. A column is 'nombre' when all its non-empty values are numbers.
   */
  extractTable(rows: CellValue[][], range: CellRange): { cols: DatasetColumn[]; rows: CellValue[][] } {
    const width = range.c1 - range.c0 + 1;
    const pick = (row: CellValue[] | undefined) =>
      Array.from({ length: width }, (_, i) => row?.[range.c0 + i] ?? '');
    const header = pick(rows[range.r0]);
    const data: CellValue[][] = [];
    for (let r = range.r0 + 1; r <= Math.min(range.r1, rows.length - 1); r++) data.push(pick(rows[r]));
    const cols = header.map((h, i): DatasetColumn => {
      const values = data.map((row) => row[i]).filter((v) => v !== '');
      const numeric = values.length > 0 && values.every((v) => typeof v === 'number');
      return { name: h === '' ? this.colLetter(range.c0 + i) : String(h), type: numeric ? 'nombre' : 'texte' };
    });
    return { cols, rows: data };
  }
}
