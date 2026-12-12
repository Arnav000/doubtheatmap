import { randomBytes } from "node:crypto";
import { describe, expect, it } from "vitest";
import { signParticipant, signSession, verifyParticipant, verifySession } from "@/lib/tokens";

// Generated per run so no key-shaped literal sits in the repo.
const SECRET = randomBytes(32).toString("base64url");
const OTHER_SECRET = randomBytes(32).toString("base64url");

describe("session tokens", () => {
  it("round-trips the teacher id", async () => {
    const token = await signSession({ teacherId: "t-1" }, SECRET);
    expect(await verifySession(token, SECRET)).toEqual({ teacherId: "t-1" });
  });

  it("rejects a token signed with another secret", async () => {
    const token = await signSession({ teacherId: "t-1" }, OTHER_SECRET);
    expect(await verifySession(token, SECRET)).toBeNull();
  });

  it("rejects a participant token used as a session", async () => {
    const token = await signParticipant({ participantId: "p-1", lectureId: "l-1" }, SECRET);
    expect(await verifySession(token, SECRET)).toBeNull();
  });

  it("rejects garbage", async () => {
    expect(await verifySession("not.a.jwt", SECRET)).toBeNull();
  });
});

describe("participant tokens", () => {
  it("verifies for the lecture it was issued for", async () => {
    const token = await signParticipant({ participantId: "p-1", lectureId: "l-1" }, SECRET);
    expect(await verifyParticipant(token, "l-1", SECRET)).toEqual({ participantId: "p-1", lectureId: "l-1" });
  });

  it("is rejected for any other lecture", async () => {
    const token = await signParticipant({ participantId: "p-1", lectureId: "l-1" }, SECRET);
    expect(await verifyParticipant(token, "l-2", SECRET)).toBeNull();
  });

  it("rejects a session token used as a participant", async () => {
    const token = await signSession({ teacherId: "t-1" }, SECRET);
    expect(await verifyParticipant(token, "l-1", SECRET)).toBeNull();
  });
});
