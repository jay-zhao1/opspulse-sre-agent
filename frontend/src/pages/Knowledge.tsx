import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Search, Trash2, Upload } from "lucide-react";
import { useState } from "react";
import { api } from "../api/client";
import { Badge, Card, ErrorBox, Modal, PageHeader, Spinner, Tabs } from "../components/ui";
import { useAuth } from "../lib/auth";
import { fmtTime } from "../lib/format";

const TYPES = ["runbook", "postmortem", "service_doc", "failure_pattern", "incident_report"];

export default function Knowledge() {
  const { can } = useAuth();
  const qc = useQueryClient();
  const [tab, setTab] = useState("search");
  const [q, setQ] = useState("database connection pool exhausted");
  const [submitted, setSubmitted] = useState(q);
  const [docType, setDocType] = useState("");
  const [openDoc, setOpenDoc] = useState<number | null>(null);
  const [uploading, setUploading] = useState(false);
  const info = useQuery({ queryKey: ["system-info"], queryFn: () => api("/api/system/info") });
  const search = useQuery({ enabled: tab === "search" && submitted.length > 1, queryKey: ["kb-search", submitted, docType],
    queryFn: () => api("/api/knowledge/search", { params: { q: submitted, doc_type: docType || undefined, top_k: 8 } }) });
  const docs = useQuery({ enabled: tab === "docs", queryKey: ["kb-docs", docType], queryFn: () => api<any[]>("/api/knowledge/documents", { params: { doc_type: docType || undefined } }) });
  const doc = useQuery({ enabled: openDoc != null, queryKey: ["kb-doc", openDoc], queryFn: () => api(`/api/knowledge/documents/${openDoc}`) });
  const del = useMutation({ mutationFn: (id: number) => api(`/api/knowledge/documents/${id}`, { method: "DELETE" }), onSuccess: () => { setOpenDoc(null); qc.invalidateQueries({ queryKey: ["kb-docs"] }); } });
  return (
    <>
      <PageHeader title="Knowledge Base" subtitle={<>Runbooks, postmortems, service docs and failure patterns, chunked and embedded in pgvector ({info.data?.embedding_model})</>}
        actions={can("engineer") && <button className="btn-primary" onClick={() => setUploading(true)}><Upload size={15} />Ingest document</button>} />
      <Tabs tabs={[{ key: "search", label: "Semantic search" }, { key: "docs", label: "Documents" }]} value={tab} onChange={setTab} />
      <div className="mt-4 flex flex-wrap gap-2">
        {tab === "search" && <form className="relative min-w-64 flex-1" onSubmit={(e) => { e.preventDefault(); setSubmitted(q); }}>
          <Search size={14} className="absolute left-2.5 top-2.5 muted" /><input className="input !pl-8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Ask the knowledge base..." aria-label="Search query" /></form>}
        <select className="input !w-auto" value={docType} onChange={(e) => setDocType(e.target.value)} aria-label="Document type"><option value="">All types</option>{TYPES.map((t) => <option key={t}>{t}</option>)}</select>
      </div>
      {tab === "search" ? (
        <div className="mt-4 space-y-3">
          {search.isLoading ? <Spinner /> : search.data?.results.map((r: any) => (
            <Card key={r.chunk_id}>
              <div className="flex flex-wrap items-center justify-between gap-2">
                <button className="text-left font-medium hover:underline" onClick={() => setOpenDoc(r.document_id)}>{r.title}{r.heading && <span className="muted"> &rsaquo; {r.heading}</span>}</button>
                <div className="flex items-center gap-2 text-xs"><Badge tone="blue">{r.doc_type}</Badge>{r.service && <Badge>{r.service}</Badge>}
                  <span className="muted" title="score = 0.75 x vector similarity + 0.25 x keyword overlap">score {r.score.toFixed(3)} (vec {r.vector_score.toFixed(2)}, kw {r.keyword_score.toFixed(2)})</span></div>
              </div>
              <p className="mt-2 whitespace-pre-wrap text-xs muted">{r.content.slice(0, 600)}</p>
              <div className="mt-2 text-[11px] muted">Source: <span className="mono">{r.source_uri}</span> | chunk #{r.chunk_id}</div>
            </Card>))}
        </div>
      ) : (
        <Card pad={false} className="mt-4">
          {docs.isLoading ? <Spinner /> : <table className="table"><thead><tr><th>Title</th><th>Type</th><th>Service</th><th>Chunks</th><th>Source</th><th>Added</th></tr></thead>
            <tbody>{docs.data?.map((d) => <tr key={d.id} className="cursor-pointer" onClick={() => setOpenDoc(d.id)}><td className="font-medium">{d.title}</td><td><Badge tone="blue">{d.doc_type}</Badge></td><td className="text-xs">{d.service ?? "-"}</td><td>{d.chunk_count}</td><td className="mono text-xs muted">{d.source_uri}</td><td className="text-xs muted">{fmtTime(d.created_at)}</td></tr>)}</tbody></table>}
        </Card>
      )}
      <Modal open={openDoc != null} onClose={() => setOpenDoc(null)} title={doc.data?.title ?? "Document"} wide>
        {doc.isLoading || !doc.data ? <Spinner /> : (<div className="space-y-3">
          <div className="flex flex-wrap gap-2 text-xs"><Badge tone="blue">{doc.data.doc_type}</Badge>{doc.data.tags.map((t: string) => <Badge key={t}>{t}</Badge>)}<span className="mono muted">{doc.data.source_uri}</span></div>
          <pre className="max-h-80 overflow-auto whitespace-pre-wrap rounded bg-[var(--surface-2)] p-3 text-xs">{doc.data.content}</pre>
          <div className="label">{doc.data.chunks.length} chunks ({doc.data.chunks[0]?.embedding_model})</div>
          <div className="max-h-48 space-y-1 overflow-auto">{doc.data.chunks.map((c: any) => <div key={c.id} className="rounded border border-[var(--border)] p-2 text-[11px]"><b>#{c.index}</b> {c.heading} <span className="muted">~{c.token_count} tokens</span></div>)}</div>
          {can("admin") && <button className="btn-danger" onClick={() => del.mutate(doc.data.id)}><Trash2 size={14} />Delete document</button>}
        </div>)}
      </Modal>
      <UploadModal open={uploading} onClose={() => setUploading(false)} />
    </>
  );
}

function UploadModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState("file");
  const [file, setFile] = useState<File | null>(null);
  const [form, setForm] = useState({ title: "", content: "", doc_type: "runbook", service: "" });
  const m = useMutation({
    mutationFn: () => {
      if (mode === "file") {
        const fd = new FormData(); fd.append("file", file!); fd.append("doc_type", form.doc_type);
        if (form.service) fd.append("service", form.service); if (form.title) fd.append("title", form.title);
        return api("/api/knowledge/upload", { method: "POST", form: fd });
      }
      return api("/api/knowledge/documents", { method: "POST", body: { ...form, service: form.service || null } });
    },
    onSuccess: () => { qc.invalidateQueries({ queryKey: ["kb-docs"] }); qc.invalidateQueries({ queryKey: ["kb-search"] }); onClose(); },
  });
  return (
    <Modal open={open} onClose={onClose} title="Ingest knowledge document">
      <Tabs tabs={[{ key: "file", label: "Upload file" }, { key: "text", label: "Paste text" }]} value={mode} onChange={setMode} />
      <form className="mt-3 space-y-3" onSubmit={(e) => { e.preventDefault(); m.mutate(); }}>
        <div className="grid grid-cols-2 gap-3">
          <div><label className="label">Type</label><select className="input" value={form.doc_type} onChange={(e) => setForm({ ...form, doc_type: e.target.value })}>{TYPES.map((t) => <option key={t}>{t}</option>)}</select></div>
          <div><label className="label">Service (optional)</label><input className="input" value={form.service} onChange={(e) => setForm({ ...form, service: e.target.value })} /></div>
        </div>
        <div><label className="label">Title{mode === "file" && " (optional)"}</label><input className="input" value={form.title} required={mode === "text"} onChange={(e) => setForm({ ...form, title: e.target.value })} /></div>
        {mode === "file" ? <div><label className="label">File (.md, .txt, .pdf, .log, .yaml, .json; max 5 MB)</label><input type="file" accept=".md,.txt,.pdf,.log,.rst,.yaml,.yml,.json" onChange={(e) => setFile(e.target.files?.[0] ?? null)} required /></div>
          : <div><label className="label">Content (markdown)</label><textarea className="input mono" rows={8} required value={form.content} onChange={(e) => setForm({ ...form, content: e.target.value })} /></div>}
        <ErrorBox error={m.error} />
        <div className="flex justify-end gap-2"><button type="button" className="btn-secondary" onClick={onClose}>Cancel</button><button className="btn-primary" disabled={m.isPending}>{m.isPending ? "Embedding..." : "Ingest"}</button></div>
      </form>
    </Modal>
  );
}
