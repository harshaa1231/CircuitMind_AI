import { headers } from "next/headers";
import { Workbench } from "@/components/Workbench";

export default async function Page() {
  // the CSP nonce lets CodeMirror's runtime <style> elements pass style-src (src/proxy.ts)
  const nonce = (await headers()).get("x-nonce") ?? "";
  return <Workbench nonce={nonce} page="live" />; // the brief's flow; the demo boards are a separate page (/demo)
}
