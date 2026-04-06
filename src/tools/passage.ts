import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { parseReference, formatReference } from "../parser/reference-parser.js";
import {
  isDataLoaded,
  notLoadedResponse,
  getChaucerData,
  findWork,
  findSectionByTale,
  getLinesInRange,
} from "../data-loader.js";
import type { ChaucerSection } from "../types.js";

export function registerPassageTools(server: McpServer) {
  server.tool(
    "get_passage",
    "Retrieve a specific passage by canonical reference. Accepts flexible formats like 'CT I.1-42', 'KnT 1234-1300', 'Tr II.456-500', 'BD 1-50'.",
    {
      reference: z.string().describe("Chaucer reference (e.g. 'CT I.1-42', 'KnT 859-900', 'Tr II.456-500', 'BD 1-50', 'GP 1-100')"),
    },
    async ({ reference }) => {
      const parsed = parseReference(reference);
      if (!parsed) {
        return {
          content: [{
            type: "text" as const,
            text: `Could not parse reference "${reference}". Try formats like: CT I.1-42, KnT 859-900, Tr II.456-500, BD 1-50, GP 1-100`,
          }],
        };
      }

      if (!isDataLoaded()) return notLoadedResponse();

      const data = getChaucerData()!;
      const work = findWork(parsed.workId);
      if (!work) {
        return {
          content: [{
            type: "text" as const,
            text: `Work "${parsed.workTitle}" not found in loaded data.`,
          }],
        };
      }

      // Find the right section
      let section: ChaucerSection | undefined;

      if (parsed.tale) {
        // Look for tale-specific section
        section = work.sections.find((s) => s.tale === parsed.tale);
      } else if (parsed.section) {
        // Look for fragment or book section
        // Prefer tale sections whose line range contains the requested line
        section = work.sections.find(
          (s) =>
            s.tale &&
            (s.fragment === parsed.section || s.book === parsed.section) &&
            s.lines.some((l) => l.lineNumber === parsed.startLine)
        );
        // Fall back to fragment/book aggregate section
        if (!section) {
          section = work.sections.find(
            (s) => s.fragment === parsed.section || s.book === parsed.section
          );
        }
      } else {
        // For simple works (BD, HF, PF, LGW), use first section
        section = work.sections[0];
      }

      if (!section || section.lines.length === 0) {
        return {
          content: [{
            type: "text" as const,
            text: `Section not found for reference "${reference}" in ${work.title}. The text data may be incomplete.`,
          }],
        };
      }

      const endLine = parsed.endLine ?? parsed.startLine;
      const lines = getLinesInRange(section, parsed.startLine, endLine);

      if (lines.length === 0) {
        return {
          content: [{
            type: "text" as const,
            text: `No lines found for ${reference} (lines ${parsed.startLine}-${endLine}) in ${section.title}. Available range: ${section.lines[0]?.lineNumber}-${section.lines[section.lines.length - 1]?.lineNumber}.`,
          }],
        };
      }

      const header = `${parsed.workTitle}${parsed.sectionTitle ? ` — ${parsed.sectionTitle}` : ""}${parsed.tale ? ` (${parsed.tale})` : ""}`;
      const lineTexts = lines.map(
        (l) => `  ${String(l.lineNumber).padStart(4)}  ${l.text}`
      );

      return {
        content: [{
          type: "text" as const,
          text: `${header}\nLines ${lines[0].lineNumber}-${lines[lines.length - 1].lineNumber}:\n\n${lineTexts.join("\n")}`,
        }],
      };
    }
  );
}
