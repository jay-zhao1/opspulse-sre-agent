import { useQuery } from "@tanstack/react-query";
import { useState } from "react";
import { api } from "../api/client";
import { Badge, Card, PageHeader, Pagination, Spinner, StatusBadge } from "../components/ui";
import { ago, fmtTime } from "../lib/format";

export default function Deployments() {
  const services = useQuery({ queryKey: ["services"], queryFn: () => api<any[]>("/api/services") });
  const [service, setService] = useState("");
  const [page, setPage] = useState(1);
  const { data, isLoading } = useQuery({ queryKey: ["deployments", service, page], queryFn: () => api("/api/deployments", { params: { service: service || undefined, page, page_size: 25 } }) });
  return (
    <>
      <PageHeader title="Deployment History" subtitle="Production rollouts across all services"
        actions={<select className="input !w-auto" value={service} onChange={(e) => { setService(e.target.value); setPage(1); }} aria-label="Service"><option value="">All services</option>{services.data?.map((s) => <option key={s.name}>{s.name}</option>)}</select>} />
      <Card pad={false}>
        {isLoading ? <Spinner /> : <div className="overflow-x-auto"><table className="table">
          <thead><tr><th>Deployed</th><th>Service</th><th>Version</th><th>Change</th><th>By</th><th>Commit</th><th>Status</th></tr></thead>
          <tbody>{data?.items.map((d: any) => (
            <tr key={d.id}><td className="whitespace-nowrap text-xs">{fmtTime(d.deployed_at)}<div className="muted">{ago(d.deployed_at)}</div></td>
              <td className="font-medium">{d.service}</td>
              <td><span className="mono text-xs">{d.previous_version ? <>{d.previous_version} &rarr; </> : null}<b>{d.version}</b></span></td>
              <td className="max-w-md text-sm">{d.change_summary}</td><td className="text-xs">{d.deployed_by}</td>
              <td className="mono text-xs muted">{d.commit_sha.slice(0, 8)}</td><td><StatusBadge status={d.status === "succeeded" ? "success" : d.status} /> <Badge>{d.environment}</Badge></td></tr>))}</tbody>
        </table></div>}
        {data && <Pagination page={page} pageSize={25} total={data.total} onPage={setPage} />}
      </Card>
    </>
  );
}
