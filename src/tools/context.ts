import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { z } from "zod";
import { parseReference } from "../parser/reference-parser.js";
import worksMetadata from "../../data/works-metadata.json";
import { isDataLoaded, getChaucerData } from "../data-loader.js";

interface TaleMeta {
  tale: string;
  title: string;
  lineRange: [number, number];
}

interface SectionMeta {
  id: string;
  title: string;
  fragment?: string;
  tales?: TaleMeta[];
}

interface WorkMeta {
  id: string;
  title: string;
  abbreviation: string;
  sections: SectionMeta[];
}

export function registerContextTools(server: McpServer) {
  server.tool(
    "get_context",
    "Get scholarly context for a Chaucer reference: which work, tale, fragment, and approximate narrative position.",
    {
      reference: z.string().describe("Chaucer reference (e.g. 'CT I.43', 'KnT 1500', 'Tr III.1')"),
    },
    async ({ reference }) => {
      const parsed = parseReference(reference);
      if (!parsed) {
        return {
          content: [{
            type: "text" as const,
            text: `Could not parse reference "${reference}". Try formats like: CT I.1, KnT 1500, Tr III.1, BD 123, GP 100`,
          }],
        };
      }

      const context: Record<string, string | number | undefined> = {
        work: parsed.workTitle,
        abbreviation: parsed.abbreviation,
        section: parsed.sectionTitle,
        line: parsed.startLine,
      };

      if (parsed.endLine) {
        context.endLine = parsed.endLine;
      }

      // For Canterbury Tales, identify the tale
      if (parsed.workId === "ct") {
        if (parsed.tale) {
          // Already identified by tale abbreviation
          context.tale = parsed.tale;
          // Look up full tale info from metadata
          const work = (worksMetadata.works as WorkMeta[]).find((w) => w.id === "ct");
          for (const section of work?.sections || []) {
            const tale = section.tales?.find((t) => t.tale === parsed.tale);
            if (tale) {
              context.taleTitle = tale.title;
              context.fragment = section.fragment;
              const pos = parsed.startLine - tale.lineRange[0];
              const total = tale.lineRange[1] - tale.lineRange[0];
              const pct = Math.round((pos / total) * 100);
              context.positionInTale = `~${pct}% through (line ${parsed.startLine} of ${tale.lineRange[0]}-${tale.lineRange[1]})`;
              break;
            }
          }
        } else if (parsed.section) {
          // Have fragment, find tale by line number
          const work = (worksMetadata.works as WorkMeta[]).find((w) => w.id === "ct");
          const section = work?.sections.find((s) => s.fragment === parsed.section);
          if (section?.tales) {
            const tale = section.tales.find(
              (t) => parsed.startLine >= t.lineRange[0] && parsed.startLine <= t.lineRange[1]
            );
            if (tale) {
              context.tale = tale.tale;
              context.taleTitle = tale.title;
              const pos = parsed.startLine - tale.lineRange[0];
              const total = tale.lineRange[1] - tale.lineRange[0];
              const pct = Math.round((pos / total) * 100);
              context.positionInTale = `~${pct}% through (line ${parsed.startLine} of ${tale.lineRange[0]}-${tale.lineRange[1]})`;
            }
          }
        }
      }

      // Add data availability note
      if (isDataLoaded()) {
        context.dataStatus = "loaded";
        // Try to get the actual line text
        const data = getChaucerData()!;
        const work = data.find((w) => w.id === parsed.workId);
        if (work) {
          for (const section of work.sections) {
            const line = section.lines.find((l) => l.lineNumber === parsed.startLine);
            if (line) {
              context.lineText = line.text;
              break;
            }
          }
        }
      } else {
        context.dataStatus = "not loaded - run npm run parse";
      }

      return {
        content: [{
          type: "text" as const,
          text: JSON.stringify(context, null, 2),
        }],
      };
    }
  );
}
