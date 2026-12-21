import type { Metadata } from "next";
import { Page } from "@/components/site-header";
import { ReportView } from "@/features/report/report-view";

export const metadata: Metadata = { title: "Interview report" };

export default async function ReportPage({ params }: PageProps<"/interview/[id]/report">) {
  const { id } = await params;
  return (
    <Page>
      <ReportView id={id} />
    </Page>
  );
}
