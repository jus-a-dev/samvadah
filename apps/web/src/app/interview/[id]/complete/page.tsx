import type { Metadata } from "next";
import { Page } from "@/components/site-header";
import { Completion } from "@/features/report/completion";

export const metadata: Metadata = { title: "Interview complete" };

export default async function CompletePage({ params }: PageProps<"/interview/[id]/complete">) {
  const { id } = await params;
  return (
    <Page narrow>
      <Completion id={id} />
    </Page>
  );
}
