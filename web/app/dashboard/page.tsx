import { redirect } from "next/navigation";

import Dashboard from "@/components/Dashboard";
import { authToken } from "@/lib/backend";

export default async function DashboardPage() {
  const token = await authToken();
  if (!token) redirect("/login");
  return <Dashboard />;
}
