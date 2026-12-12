"use client";

import { useRouter } from "next/navigation";
import { postJson } from "@/components/ui";

export function LogoutButton() {
  const router = useRouter();
  async function logout() {
    await postJson("/api/auth/logout").catch(() => undefined);
    router.replace("/login");
    router.refresh();
  }
  return (
    <button onClick={logout} className="text-sm font-medium text-ink-muted hover:text-ink">
      Log out
    </button>
  );
}
