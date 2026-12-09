import { Injectable } from '@angular/core';

/** Filename patterns of reusable dataset descriptors (glob, matched like the back end's fnmatch). */
@Injectable({ providedIn: 'root' })
export class FilenamePatternService {
  /** 'JV3_Matisse_2026-05.xlsx' → 'JV*_Matisse_*-*.xlsx' (each digit run becomes *). */
  suggest(filename: string): string {
    return filename.replace(/\d+/g, '*');
  }

  /**
   * Case-insensitive glob: `*` any run, `?` one character.
   * shortcut: `[...]` classes are matched literally (fnmatch treats them as sets); upgrade if users need them.
   */
  matches(pattern: string, filename: string): boolean {
    const body = [...pattern]
      .map((ch) => (ch === '*' ? '.*' : ch === '?' ? '.' : ch.replace(/[.+^${}()|[\]\\]/g, '\\$&')))
      .join('');
    return new RegExp(`^${body}$`, 'is').test(filename);
  }
}
