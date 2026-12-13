import { describe, expect, it } from "vitest";
import { JOIN_CODE_ALPHABET, JOIN_CODE_LENGTH, generateJoinCode, normaliseJoinCode } from "@/lib/join-code";
import { windowStart } from "@/lib/rate-limit-window";
import { isUuid, safeNextPath } from "@/lib/paths";
import { isTeacherPdfPath, rejectBlob, teacherUploadPrefix } from "@/lib/upload";

describe("join codes", () => {
  it("generates codes of the right length from the unambiguous alphabet", () => {
    for (let i = 0; i < 200; i++) {
      const code = generateJoinCode();
      expect(code).toHaveLength(JOIN_CODE_LENGTH);
      for (const ch of code) expect(JOIN_CODE_ALPHABET).toContain(ch);
    }
  });

  it("normalises what students type", () => {
    expect(normaliseJoinCode(" abc-234 ")).toBe("ABC234");
    expect(normaliseJoinCode("abc2345678")).toBe("ABC234");
    // Ambiguous characters are not in the alphabet, so they are dropped.
    expect(normaliseJoinCode("O0I1L")).toBe("");
  });
});

describe("rate-limit windows", () => {
  it("aligns to the start of the window", () => {
    const now = new Date("2026-12-12T10:07:30.000Z");
    expect(windowStart(now, 600).toISOString()).toBe("2026-12-12T10:00:00.000Z");
    expect(windowStart(now, 3600).toISOString()).toBe("2026-12-12T10:00:00.000Z");
  });

  it("puts the window boundary in the new window", () => {
    const boundary = new Date("2026-12-12T10:10:00.000Z");
    expect(windowStart(boundary, 600).toISOString()).toBe("2026-12-12T10:10:00.000Z");
  });
});

describe("upload rules", () => {
  const limits = { maxBytes: 20 * 1024 * 1024 };
  const ok = { contentType: "application/pdf", size: 1_000_000 };

  it("accepts a normal PDF", () => {
    expect(rejectBlob(ok, limits)).toBeNull();
  });

  it.each([
    [{ ...ok, contentType: "image/png" }, "PDF"],
    [{ ...ok, contentType: undefined }, "PDF"],
    [{ ...ok, size: 0 }, "empty"],
    [{ ...ok, size: limits.maxBytes + 1 }, "larger"],
  ])("rejects %o", (blob, reason) => {
    expect(rejectBlob(blob, limits)).toContain(reason);
  });

  it("accepts exactly the size limit", () => {
    expect(rejectBlob({ ...ok, size: limits.maxBytes }, limits)).toBeNull();
  });

  it("scopes uploads to the teacher", () => {
    expect(teacherUploadPrefix("t-1")).toBe("uploads/t-1/");
    expect("uploads/t-10/x".startsWith(teacherUploadPrefix("t-1"))).toBe(false);
  });

  it("only allows PDF names under the teacher's own prefix", () => {
    expect(isTeacherPdfPath("uploads/t-1/a.pdf", "t-1")).toBe(true);
    expect(isTeacherPdfPath("uploads/t-1/a.png", "t-1")).toBe(false);
    expect(isTeacherPdfPath("uploads/t-10/a.pdf", "t-1")).toBe(false);
    expect(isTeacherPdfPath("uploads/t-1/../t-2/a.pdf", "t-1")).toBe(false);
  });
});

describe("post-login redirect", () => {
  it.each([
    ["/teacher/lectures/abc", "/teacher/lectures/abc"],
    ["/teacher?x=1", "/teacher?x=1"],
    ["//evil.com", "/teacher"],
    ["/\\evil.com", "/teacher"],
    ["https://evil.com", "/teacher"],
    ["javascript:alert(1)", "/teacher"],
    ["teacher", "/teacher"],
    ["/\tevil", "/teacher"],
    ["", "/teacher"],
    [null, "/teacher"],
  ])("%s -> %s", (next, expected) => {
    expect(safeNextPath(next)).toBe(expected);
  });
});

describe("uuid check", () => {
  it("accepts Postgres UUIDs and rejects anything else", () => {
    expect(isUuid("2c9c4879-ef9c-47a4-af51-3907a0d3a9ed")).toBe(true);
    expect(isUuid("not-a-uuid")).toBe(false);
    expect(isUuid("2c9c4879-ef9c-47a4-af51-3907a0d3a9ed' OR 1=1")).toBe(false);
  });
});
