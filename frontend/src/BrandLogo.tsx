export const BRAND_LOGO_PATH = "/logo/icononly_transparent_nobuffer.png";

export function BrandLogo() {
  return (
    <span className="brand-mark" aria-hidden="true">
      <img src={BRAND_LOGO_PATH} alt="" />
    </span>
  );
}
