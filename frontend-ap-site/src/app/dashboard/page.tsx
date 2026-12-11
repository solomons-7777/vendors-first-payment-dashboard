import { DashboardView } from "@/components/dashboard/DashboardView";

export default async function DashboardPage({
  searchParams,
}: {
  searchParams: Promise<{ upload?: string | string[] }>;
}) {
  const { upload } = await searchParams;
  return <DashboardView uploadId={typeof upload === "string" ? upload : undefined} />;
}
