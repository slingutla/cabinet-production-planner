import { useEffect, useState } from "react";

// #/orders/SO-104 selects an order, so a link can open a case directly.
const parse = () => {
  const m = window.location.hash.match(/^#\/orders\/([^/]+)$/);
  return m ? decodeURIComponent(m[1]) : null;
};

export function useHashOrder(): [string | null, (id: string | null) => void] {
  const [id, setId] = useState<string | null>(parse);
  useEffect(() => {
    const onHash = () => setId(parse());
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const select = (next: string | null) => {
    window.location.hash = next ? `/orders/${encodeURIComponent(next)}` : "";
    setId(next);
  };
  return [id, select];
}
