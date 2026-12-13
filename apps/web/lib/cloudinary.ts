import "server-only";
import { v2 as cloudinary } from "cloudinary";
import { env } from "@/lib/env";
import type { AssetFacts } from "@/lib/upload";

function configured() {
  const c = env.cloudinary();
  cloudinary.config({
    cloud_name: c.cloudName,
    api_key: c.apiKey,
    api_secret: c.apiSecret,
    secure: true,
    upload_prefix: c.apiPrefix,
  });
  return { sdk: cloudinary, ...c };
}

/** Parameters the browser needs for one signed, direct-to-Cloudinary upload.
 * The server picks the public_id, so the client can't write outside its prefix,
 * and allowed_formats is part of the signature, so it can't be dropped. */
export function signPdfUpload(publicId: string) {
  const { sdk, cloudName, apiKey, apiSecret, apiPrefix } = configured();
  const timestamp = Math.floor(Date.now() / 1000);
  const params = { public_id: publicId, allowed_formats: "pdf", timestamp };
  const signature = sdk.utils.api_sign_request(params, apiSecret);
  return {
    uploadUrl: `${apiPrefix}/v1_1/${cloudName}/image/upload`,
    fields: { ...params, api_key: apiKey, signature },
  };
}

/** Facts about the asset straight from Cloudinary. Never trust the client's. */
export async function fetchAssetFacts(publicId: string): Promise<AssetFacts | null> {
  const { sdk } = configured();
  try {
    const res = await sdk.api.resource(publicId, { resource_type: "image", pages: true });
    return { format: res.format, bytes: res.bytes, pages: res.pages };
  } catch {
    return null;
  }
}

export async function deleteAsset(publicId: string): Promise<void> {
  const { sdk } = configured();
  await sdk.uploader.destroy(publicId, { resource_type: "image", invalidate: true });
}

/** A JPEG render of one PDF page, capped at 1600px wide. */
export function slideImageUrl(publicId: string, page: number): string {
  const { sdk } = configured();
  return sdk.url(publicId, {
    resource_type: "image",
    format: "jpg",
    page,
    secure: true,
    transformation: [{ width: 1600, crop: "limit" }],
  });
}
