import { loadFactoryReading } from "../displayReading";
import { readWaitLamps } from "../readWaitLamps";

export const dynamic = "force-dynamic";

export async function GET() {
  const reading = await loadFactoryReading();
  const waitReading = await readWaitLamps(reading.data?.signals.now_lines_issue);
  return Response.json({ ...reading, waitReading }, {
    headers: { "Cache-Control": "no-store" },
  });
}
