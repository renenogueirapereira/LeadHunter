export type Mission = {
  id:number; name:string; config:Record<string, unknown>; status:string; started_at:string|null; completed_at:string|null;
  searched_count:number; found_count:number; qualified_count:number; discarded_count:number; estimated_cost:number; error:string|null; created_at:string;
};
export type Lead = {
  id:number; name:string; username?:string; company?:string; niche?:string; location?:string; country?:string; followers?:number;
  score:number; qualified:boolean; source:string; source_url?:string; profile_url?:string; photo_url?:string; bio?:string; email?:string; phone?:string;
  website?:string; reason?:string; evidence:string[]; missing_information:string[]; message?:string; approach_reason?:string; opportunity?:string; next_step?:string; demo:boolean; discovered_at:string;
};
