import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import {
  getChaucerData,
  getSearchIndex,
  isDataLoaded,
  isIndexLoaded,
  notLoadedResponse,
  findWork,
} from "../data-loader.js";
import { formatReference } from "../parser/reference-parser.js";

export function registerSearchTools(server: McpServer) {
  server.tool(
    "search_chaucer",
    "Full-text search across all of Chaucer's works. Returns matching lines with context and canonical references.",
    {
      query: z.string().describe("Search query (case-insensitive, supports Middle English)"),
      work: z.string().optional().describe("Filter to a specific work by ID or abbreviation (e.g. 'ct', 'troilus', 'BD')"),
      context_lines: z.number().optional().describe("Number of context lines before/after each match (default 2)"),
      max_results: z.number().optional().describe("Maximum results to return (default 20)"),
    },
    async ({ query, work, context_lines, max_results }) => {
      if (!isDataLoaded()) return notLoadedResponse();

      const data = getChaucerData()!;
      const ctxSize = context_lines ?? 2;
      const limit = max_results ?? 20;
      const queryLower = query.toLowerCase();
      const results: Array<{
        reference: string;
        work: string;
        section: string;
        line: { lineNumber: number; text: string };
        context: Array<{ lineNumber: number; text: string }>;
      }> = [];

      // Determine which works to search
      const worksToSearch = work
        ? [findWork(work)].filter(Boolean) as typeof data
        : data;

      if (work && worksToSearch.length === 0) {
        return {
          content: [{
            type: "text" as const,
            text: `Work "${work}" not found. Use list_works to see available works.`,
          }],
        };
      }

      for (const w of worksToSearch) {
        // Only search tale/book sections, not fragment aggregates (to avoid duplicates)
        const sections = w.sections.filter(
          (s) => s.tale || s.book || !w.sections.some((o) => o !== s && o.fragment === s.fragment && o.tale)
        );

        for (const section of sections) {
          for (let i = 0; i < section.lines.length; i++) {
            if (results.length >= limit) break;

            const line = section.lines[i];
            if (line.text.toLowerCase().includes(queryLower)) {
              // Gather context lines
              const ctxStart = Math.max(0, i - ctxSize);
              const ctxEnd = Math.min(section.lines.length - 1, i + ctxSize);
              const context = [];
              for (let j = ctxStart; j <= ctxEnd; j++) {
                if (j !== i) {
                  context.push({
                    lineNumber: section.lines[j].lineNumber,
                    text: section.lines[j].text,
                  });
                }
              }

              const ref = formatReference(
                w.abbreviation,
                section.fragment || section.book,
                line.lineNumber
              );

              results.push({
                reference: ref,
                work: w.title,
                section: section.title,
                line: { lineNumber: line.lineNumber, text: line.text },
                context,
              });
            }
          }
          if (results.length >= limit) break;
        }
        if (results.length >= limit) break;
      }

      if (results.length === 0) {
        return {
          content: [{
            type: "text" as const,
            text: `No results found for "${query}"${work ? ` in ${work}` : ""}. Try a different spelling (Middle English varies) or broaden your search.`,
          }],
        };
      }

      return {
        content: [{
          type: "text" as const,
          text: JSON.stringify(
            {
              query,
              totalResults: results.length,
              results,
            },
            null,
            2
          ),
        }],
      };
    }
  );
}
