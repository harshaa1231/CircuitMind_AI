import type { Metadata } from "next";
import { headers } from "next/headers";
import { Workbench } from "@/components/Workbench";

export const metadata: Metadata = { title: "CircuitMind · demo boards" };

/** The demo boards page: saved runs of real model output, simulated and verified again in the browser. */
export default async function DemoPage() {
  const nonce = (await headers()).get("x-nonce") ?? "";
  return <Workbench nonce={nonce} page="demo" />;
}
