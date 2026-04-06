/**
 * Parse flexible Chaucer reference strings into canonical form.
 *
 * Supported formats (all case-insensitive):
 *
 * Canterbury Tales by fragment:
 *   "CT I.1-42", "CT I 1-42", "Canterbury Tales I.1-42"
 *   "Fragment I, lines 1-42", "Fragment I lines 1-42", "Frag I 1-42"
 *   "CT Fragment I 1-42"
 *
 * Canterbury Tales by tale abbreviation:
 *   "KnT 1234-1300", "GP 1-100", "WBP 1-50"
 *   "Knight's Tale 1234-1300", "General Prologue 1-100"
 *   "Miller 3187-3200", "Wife of Bath 1-50"
 *
 * Troilus and Criseyde:
 *   "Tr II.456-500", "Tr 2.456-500", "Troilus II.456"
 *   "Troilus and Criseyde Book 2 lines 456-500"
 *   "TC II 456-500", "T&C 2.456"
 *
 * Other works:
 *   "BD 1-50", "Book of the Duchess 1-50"
 *   "HF 100-200", "House of Fame 100-200"
 *   "PF 1-50", "Parliament of Fowls 1-50"
 *   "LGW 1-100", "Legend of Good Women 1-100"
 *   "Bo 1.pr1", "Astr 2.1"
 */

import worksMetadata from "../../data/works-metadata.json";

const ROMAN: Record<string, number> = {
  I: 1, II: 2, III: 3, IV: 4, V: 5,
  VI: 6, VII: 7, VIII: 8, IX: 9, X: 10,
};

const ROMAN_FROM_NUM: Record<number, string> = Object.fromEntries(
  Object.entries(ROMAN).map(([k, v]) => [v, k])
);

// Roman numeral pattern (I-X)
const ROMAN_PAT = "(?:I{1,3}V?|VI{0,3}|IX|X)";

export interface ParsedReference {
  workId: string;
  workTitle: string;
  abbreviation: string;
  section?: string;       // fragment or book roman numeral
  sectionTitle?: string;
  tale?: string;          // tale abbreviation if applicable
  startLine: number;
  endLine?: number;
}

const taleAbbrevs = worksMetadata.taleAbbreviations as Record<
  string,
  { title: string; fragment: string; lineRange: [number, number] }
>;

// Map of full/partial tale names to abbreviations (lowercased keys)
const TALE_NAMES: Record<string, string> = {
  "general prologue": "GP",
  "knight's tale": "KnT", "knights tale": "KnT", "knight": "KnT",
  "miller's tale": "MilT", "millers tale": "MilT", "miller": "MilT",
  "reeve's tale": "RvT", "reeves tale": "RvT", "reeve": "RvT",
  "cook's tale": "CkT", "cooks tale": "CkT", "cook": "CkT",
  "man of law's tale": "MLT", "man of laws tale": "MLT", "man of law": "MLT",
  "wife of bath's prologue": "WBP", "wife of baths prologue": "WBP",
  "wife of bath's tale": "WBT", "wife of baths tale": "WBT", "wife of bath": "WBP",
  "friar's tale": "FrT", "friars tale": "FrT", "friar": "FrT",
  "summoner's tale": "SumT", "summoners tale": "SumT", "summoner": "SumT",
  "clerk's tale": "ClT", "clerks tale": "ClT", "clerk": "ClT",
  "merchant's tale": "MerT", "merchants tale": "MerT", "merchant": "MerT",
  "squire's tale": "SqT", "squires tale": "SqT", "squire": "SqT",
  "franklin's tale": "FranT", "franklins tale": "FranT", "franklin": "FranT",
  "pardoner's tale": "PardT", "pardoners tale": "PardT", "pardoner": "PardT",
  "shipman's tale": "ShT", "shipmans tale": "ShT", "shipman": "ShT",
  "prioress's tale": "PrT", "prioress tale": "PrT", "prioress": "PrT",
  "sir thopas": "Thop", "thopas": "Thop",
  "melibee": "Mel", "tale of melibee": "Mel",
  "monk's tale": "MkT", "monks tale": "MkT", "monk": "MkT",
  "nun's priest's tale": "NPT", "nuns priests tale": "NPT", "nun's priest": "NPT",
  "second nun's tale": "SNT", "second nuns tale": "SNT", "second nun": "SNT",
  "canon's yeoman's tale": "CYT", "canon yeomans tale": "CYT", "canon's yeoman": "CYT",
  "manciple's tale": "ManT", "manciples tale": "ManT", "manciple": "ManT",
  "parson's tale": "ParsT", "parsons tale": "ParsT", "parson": "ParsT",
  "retraction": "Ret", "chaucer's retraction": "Ret",
};

// Work abbreviations and aliases
const WORK_ABBREVS: Record<string, { id: string; title: string; abbr: string }> = {
  bd: { id: "bd", title: "The Book of the Duchess", abbr: "BD" },
  hf: { id: "hf", title: "The House of Fame", abbr: "HF" },
  pf: { id: "pf", title: "The Parliament of Fowls", abbr: "PF" },
  lgw: { id: "lgw", title: "The Legend of Good Women", abbr: "LGW" },
  bo: { id: "boece", title: "Boece", abbr: "Bo" },
  astr: { id: "astr", title: "A Treatise on the Astrolabe", abbr: "Astr" },
};

// Full name aliases (lowercased)
const WORK_NAMES: Record<string, string> = {
  "book of the duchess": "bd",
  "house of fame": "hf",
  "parliament of fowls": "pf",
  "parlement of foules": "pf",
  "legend of good women": "lgw",
  "boece": "bo",
  "treatise on the astrolabe": "astr",
  "astrolabe": "astr",
};

/**
 * Normalize a roman numeral or arabic number to a roman numeral string.
 */
function toRoman(s: string): string | null {
  const upper = s.toUpperCase().trim();
  if (ROMAN[upper] !== undefined) return upper;
  const num = parseInt(s);
  if (!isNaN(num) && ROMAN_FROM_NUM[num]) return ROMAN_FROM_NUM[num];
  return null;
}

/**
 * Extract line range from end of string: "123", "123-456", "lines 123-456"
 */
function extractLineRange(s: string): { startLine: number; endLine?: number; prefix: string } | null {
  // Try "lines 123-456" or "line 123-456" or "l. 123-456"
  const linesMatch = s.match(/^(.*?)(?:lines?\s*\.?\s*)(\d+)\s*[-–]\s*(\d+)\s*$/i);
  if (linesMatch) {
    return {
      prefix: linesMatch[1].trim(),
      startLine: parseInt(linesMatch[2]),
      endLine: parseInt(linesMatch[3]),
    };
  }

  // Try "lines 123" or "line 123"
  const lineMatch = s.match(/^(.*?)(?:lines?\s*\.?\s*)(\d+)\s*$/i);
  if (lineMatch) {
    return {
      prefix: lineMatch[1].trim(),
      startLine: parseInt(lineMatch[2]),
    };
  }

  // Try "123-456" at end
  const rangeMatch = s.match(/^(.*?)\s*(\d+)\s*[-–]\s*(\d+)\s*$/);
  if (rangeMatch) {
    return {
      prefix: rangeMatch[1].trim(),
      startLine: parseInt(rangeMatch[2]),
      endLine: parseInt(rangeMatch[3]),
    };
  }

  // Try just "123" at end
  const numMatch = s.match(/^(.*?)\s+(\d+)\s*$/);
  if (numMatch) {
    return {
      prefix: numMatch[1].trim(),
      startLine: parseInt(numMatch[2]),
    };
  }

  return null;
}

function makeCTRef(
  fragment: string,
  startLine: number,
  endLine?: number,
  tale?: string
): ParsedReference {
  return {
    workId: "ct",
    workTitle: "The Canterbury Tales",
    abbreviation: "CT",
    section: fragment,
    sectionTitle: `Fragment ${fragment}`,
    tale,
    startLine,
    endLine,
  };
}

export function parseReference(input: string): ParsedReference | null {
  // Normalize: trim, collapse whitespace, normalize dashes
  let s = input.trim().replace(/\s+/g, " ").replace(/[–—]/g, "-");

  // Strip trailing comma/period
  s = s.replace(/[,.]$/, "").trim();

  // ── 1. Tale abbreviation: "KnT 859-2482", "GP 1-100" ──
  const taleAbbrMatch = s.match(
    /^(GP|KnT|MilT|RvT|CkT|MLT|WBP|WBT|FrT|SumT|ClT|MerT|SqT|FranT|PardT|ShT|PrT|Thop|Mel|MkT|NPT|SNT|CYT|ManT|ParsT|Ret)\s*\.?\s*(\d+)(?:\s*-\s*(\d+))?$/i
  );
  if (taleAbbrMatch) {
    // Find the canonical abbreviation (case-sensitive match)
    const inputAbbrev = taleAbbrMatch[1];
    const canonicalAbbrev = Object.keys(taleAbbrevs).find(
      (k) => k.toLowerCase() === inputAbbrev.toLowerCase()
    );
    if (canonicalAbbrev) {
      const tale = taleAbbrevs[canonicalAbbrev];
      return makeCTRef(
        tale.fragment,
        parseInt(taleAbbrMatch[2]),
        taleAbbrMatch[3] ? parseInt(taleAbbrMatch[3]) : undefined,
        canonicalAbbrev
      );
    }
  }

  // ── 2. CT Fragment: "CT I.1-42", "CT I 1-42", "CT Fragment I 1-42" ──
  const ctFragMatch = s.match(
    /^(?:CT|Canterbury\s+Tales)\s+(?:Fragment\s+)?([IVX]+|\d+)\s*[.\s,]+\s*(?:lines?\s+)?(\d+)(?:\s*-\s*(\d+))?$/i
  );
  if (ctFragMatch) {
    const frag = toRoman(ctFragMatch[1]);
    if (frag) {
      const startLine = parseInt(ctFragMatch[2]);
      const endLine = ctFragMatch[3] ? parseInt(ctFragMatch[3]) : undefined;
      // Try to identify the tale
      const taleEntry = findTaleByFragmentAndLine(frag, startLine);
      return makeCTRef(frag, startLine, endLine, taleEntry?.tale);
    }
  }

  // ── 3. "Fragment I, lines 1-42" / "Frag I 1-42" ──
  const fragMatch = s.match(
    /^(?:Frag(?:ment)?)\s+([IVX]+|\d+)\s*[,.\s]+\s*(?:lines?\s+)?(\d+)(?:\s*-\s*(\d+))?$/i
  );
  if (fragMatch) {
    const frag = toRoman(fragMatch[1]);
    if (frag) {
      const startLine = parseInt(fragMatch[2]);
      const endLine = fragMatch[3] ? parseInt(fragMatch[3]) : undefined;
      const taleEntry = findTaleByFragmentAndLine(frag, startLine);
      return makeCTRef(frag, startLine, endLine, taleEntry?.tale);
    }
  }

  // ── 4. Troilus: "Tr II.456-500", "TC 2.456", "Troilus and Criseyde Book 2 lines 456-500" ──
  const trMatch = s.match(
    /^(?:Tr|TC|T&C|Troilus(?:\s+and\s+Criseyde)?)\s+(?:Book\s+)?([IVX]+|\d+)\s*[.\s,]+\s*(?:lines?\s+)?(\d+)(?:\s*-\s*(\d+))?$/i
  );
  if (trMatch) {
    const book = toRoman(trMatch[1]);
    if (book) {
      return {
        workId: "troilus",
        workTitle: "Troilus and Criseyde",
        abbreviation: "Tr",
        section: book,
        sectionTitle: `Book ${book}`,
        startLine: parseInt(trMatch[2]),
        endLine: trMatch[3] ? parseInt(trMatch[3]) : undefined,
      };
    }
  }

  // ── 5. Simple works by abbreviation: "BD 1-50", "HF 100-200" ──
  const workAbbrMatch = s.match(
    /^(BD|HF|PF|LGW|Bo|Astr)\s+(\d+)(?:\s*-\s*(\d+))?$/i
  );
  if (workAbbrMatch) {
    const key = workAbbrMatch[1].toLowerCase();
    const work = WORK_ABBREVS[key];
    if (work) {
      return {
        workId: work.id,
        workTitle: work.title,
        abbreviation: work.abbr,
        startLine: parseInt(workAbbrMatch[2]),
        endLine: workAbbrMatch[3] ? parseInt(workAbbrMatch[3]) : undefined,
      };
    }
  }

  // ── 6. Full tale names: "Knight's Tale 1234-1300", "General Prologue 1-100" ──
  const lineRange = extractLineRange(s);
  if (lineRange) {
    const prefix = lineRange.prefix.toLowerCase()
      .replace(/^the\s+/, "")
      .replace(/[''\u2019]/g, "'");

    // Check tale names
    const taleAbbrev = TALE_NAMES[prefix];
    if (taleAbbrev) {
      const tale = taleAbbrevs[taleAbbrev];
      if (tale) {
        return makeCTRef(
          tale.fragment,
          lineRange.startLine,
          lineRange.endLine,
          taleAbbrev
        );
      }
    }

    // Check work names
    for (const [name, key] of Object.entries(WORK_NAMES)) {
      if (prefix === name || prefix === `the ${name}`) {
        const work = WORK_ABBREVS[key];
        if (work) {
          return {
            workId: work.id,
            workTitle: work.title,
            abbreviation: work.abbr,
            startLine: lineRange.startLine,
            endLine: lineRange.endLine,
          };
        }
      }
    }

    // Check for Troilus full name
    const trPrefixMatch = prefix.match(
      /^(?:troilus(?:\s+and\s+criseyde)?)\s+(?:book\s+)?([ivx]+|\d+)$/
    );
    if (trPrefixMatch) {
      const book = toRoman(trPrefixMatch[1]);
      if (book) {
        return {
          workId: "troilus",
          workTitle: "Troilus and Criseyde",
          abbreviation: "Tr",
          section: book,
          sectionTitle: `Book ${book}`,
          startLine: lineRange.startLine,
          endLine: lineRange.endLine,
        };
      }
    }
  }

  return null;
}

/**
 * Find which tale a line belongs to given a fragment.
 */
function findTaleByFragmentAndLine(
  fragment: string,
  lineNumber: number
): { tale: string; title: string } | undefined {
  for (const [abbrev, info] of Object.entries(taleAbbrevs)) {
    if (
      info.fragment === fragment &&
      lineNumber >= info.lineRange[0] &&
      lineNumber <= info.lineRange[1]
    ) {
      return { tale: abbrev, title: info.title };
    }
  }
  return undefined;
}

/**
 * Format a canonical reference string.
 */
export function formatReference(
  workAbbrev: string,
  section: string | undefined,
  lineNumber: number
): string {
  if (section) {
    return `${workAbbrev} ${section}.${lineNumber}`;
  }
  return `${workAbbrev} ${lineNumber}`;
}
