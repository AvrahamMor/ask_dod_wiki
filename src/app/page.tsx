import DashboardClient from "@/components/DashboardClient";
import { getDashboardData } from "@/lib/analytics-service";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const initialData = await getDashboardData("all");
  return <DashboardClient initialData={initialData} />;
}
