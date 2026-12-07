const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

async function request<T>(path:string, init?:RequestInit):Promise<T> {
  const response = await fetch(`${API}${path}`, {...init,headers:{"Content-Type":"application/json",...init?.headers}});
  if (!response.ok) throw new Error(await response.text());
  return response.json();
}

export const api = {
  health:()=>request<{status:string;mock_mode:boolean}>("/api/health"),
  integrations:()=>request<any>("/api/integrations/status"),
  missions:()=>request<any[]>("/api/missions"),
  mission:(id:number)=>request<any>(`/api/missions/${id}`),
  createMission:(body:any)=>request<any>("/api/missions",{method:"POST",body:JSON.stringify(body)}),
  startMission:(id:number)=>request<any>(`/api/missions/${id}/start`,{method:"POST"}),
  cancelMission:(id:number)=>request<any>(`/api/missions/${id}/cancel`,{method:"POST"}),
  missionEvents:(id:number)=>request<any[]>(`/api/missions/${id}/events`),
  leads:(params=new URLSearchParams())=>request<{items:any[];total:number;page:number;page_size:number;}>(`/api/leads?${params}`),
  patchLead:(id:number,body:any)=>request<any>(`/api/leads/${id}`,{method:"PATCH",body:JSON.stringify(body)}),
  deleteLead:(id:number)=>request<any>(`/api/leads/${id}`,{method:"DELETE"}),
};
