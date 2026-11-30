import { ApiStatus } from "@/components/ui/api-status";

// Placeholder landing page for the scaffold phase. The real landing page
// (particle hero, exploded pipeline, blueprint lens) arrives in phase 9.
export default function Home() {
  return (
    <main className="mx-auto flex min-h-dvh max-w-5xl flex-col justify-center gap-8 px-6">
      <p className="text-muted font-mono text-xs tracking-[0.3em] uppercase">Strata</p>
      <h1 className="font-serif text-6xl leading-[0.95] md:text-8xl">
        Every document, broken down to <em className="text-amber">what matters.</em>
      </h1>
      <p className="text-muted max-w-xl text-lg">
        An agentic RAG engine: hybrid retrieval, reranking, a groundedness critic, and an MCP server
        so any AI agent can use your docs as a tool.
      </p>
      <ApiStatus />
    </main>
  );
}
