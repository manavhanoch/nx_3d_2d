// FastAPI 422 bodies list one entry per bad field; show their messages, not "[object Object]".
export const detailText = (d) => (Array.isArray(d) ? d.map((x) => `${(x.loc || []).slice(1).join('.')}: ${x.msg}`).join('; ') : d);
