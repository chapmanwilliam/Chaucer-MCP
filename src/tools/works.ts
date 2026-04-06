import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import worksMetadata from "../../data/works-metadata.json";
import {
  isDataLoaded,
  notLoadedResponse,
  getChaucerData,
  findWork,
  findSectionByTale,
} from "../data-loader.js";

interface TaleMeta {
  id: string;
  tale: string;
  title: string;
  lineRange: [number, number];
}

interface SectionMeta {
  id: string;
  title: string;
  fragment?: string;
  book?: string;
  tales?: TaleMeta[];
}

interface WorkMeta {
  id: string;
  title: string;
  abbreviation: string;
  sections: SectionMeta[];
}

export function registerWorksTools(server: McpServer) {
  server.tool(
    "list_works",
    "List all available Chaucer works with their sections, tales, fragments, and line ranges",
    {},
    async () => {
      const works = (worksMetadata.works as WorkMeta[]).map((w) => ({
        id: w.id,
        title: w.title,
        abbreviation: w.abbreviation,
        sections: w.sections.map((s) => ({
          id: s.id,
          title: s.title,
          fragment: s.fragment,
          book: s.book,
          tales: s.tales?.map((t) => ({
            abbreviation: t.tale,
            title: t.title,
            lineRange: `${t.lineRange[0]}-${t.lineRange[1]}`,
          })),
        })),
      }));

      // Add data availability info
      const dataAvailable = isDataLoaded();

      return {
        content: [
          {
            type: "text" as const,
            text: JSON.stringify({ dataAvailable, works }, null, 2),
          },
        ],
      };
    }
  );

  server.tool(
    "get_work",
    "Retrieve the full text of a Chaucer work or tale by its ID or abbreviation. For long works, results are paginated.",
    {
      id: z.string().describe("Work or tale ID/abbreviation (e.g. 'KnT', 'Troilus', 'BD', 'GP')"),
      page: z.number().optional().describe("Page number for paginated results (default 1, 100 lines per page)"),
    },
    async ({ id, page }) => {
      if (!isDataLoaded()) return notLoadedResponse();

      const pageNum = page ?? 1;
      const pageSize = 100;

      // Try as tale abbreviation first
      const taleResult = findSectionByTale(id);
      if (taleResult) {
        const { work, section } = taleResult;
        const totalLines = section.lines.length;
        const totalPages = Math.ceil(totalLines / pageSize);
        const start = (pageNum - 1) * pageSize;
        const end = Math.min(start + pageSize, totalLines);
        const pageLines = section.lines.slice(start, end);

        if (pageLines.length === 0) {
          return {
            content: [{
              type: "text" as const,
              text: `Page ${pageNum} out of range. ${section.title} has ${totalPages} pages.`,
            }],
          };
        }

        const lineTexts = pageLines.map(
          (l) => `  ${String(l.lineNumber).padStart(4)}  ${l.text}`
        );

        return {
          content: [{
            type: "text" as const,
            text: `${work.title} — ${section.title}\nPage ${pageNum}/${totalPages} (${totalLines} lines total)\n\n${lineTexts.join("\n")}${pageNum < totalPages ? `\n\n[Use page: ${pageNum + 1} for next page]` : ""}`,
          }],
        };
      }

      // Try as work ID/abbreviation
      const work = findWork(id);
      if (!work) {
        return {
          content: [{
            type: "text" as const,
            text: `Work or tale "${id}" not found. Use list_works to see available works and abbreviations.`,
          }],
        };
      }

      // For multi-section works, get all unique lines (skip fragment aggregates)
      const taleSections = work.sections.filter((s) => s.tale || s.book);
      const sections = taleSections.length > 0 ? taleSections : work.sections;
      const allLines = sections.flatMap((s) => s.lines);
      const totalLines = allLines.length;
      const totalPages = Math.ceil(totalLines / pageSize);
      const start = (pageNum - 1) * pageSize;
      const end = Math.min(start + pageSize, totalLines);
      const pageLines = allLines.slice(start, end);

      if (pageLines.length === 0) {
        return {
          content: [{
            type: "text" as const,
            text: `Page ${pageNum} out of range. ${work.title} has ${totalPages} pages.`,
          }],
        };
      }

      const lineTexts = pageLines.map(
        (l) => `  ${String(l.lineNumber).padStart(4)}  ${l.text}`
      );

      return {
        content: [{
          type: "text" as const,
          text: `${work.title}\nPage ${pageNum}/${totalPages} (${totalLines} lines total)\n\n${lineTexts.join("\n")}${pageNum < totalPages ? `\n\n[Use page: ${pageNum + 1} for next page]` : ""}`,
        }],
      };
    }
  );
}
