export interface PhoneRegion {
  code: string;
  name: string;
  dial_code: string;
  national_length: number;
  flag: string;
  limit?: number;
  used?: number;
  remaining?: number;
}

// Kept in sync with backend/app/services/phone_regions.py. Used to render the
// login region picker before the backend responds (and when it is offline).
export const PHONE_REGIONS: PhoneRegion[] = [
  { code: "IN", name: "India", dial_code: "+91", national_length: 10, flag: "🇮🇳" },
  { code: "US", name: "United States", dial_code: "+1", national_length: 10, flag: "🇺🇸" },
  { code: "GB", name: "United Kingdom", dial_code: "+44", national_length: 10, flag: "🇬🇧" },
  { code: "AE", name: "United Arab Emirates", dial_code: "+971", national_length: 9, flag: "🇦🇪" },
  { code: "SA", name: "Saudi Arabia", dial_code: "+966", national_length: 9, flag: "🇸🇦" },
  { code: "AU", name: "Australia", dial_code: "+61", national_length: 9, flag: "🇦🇺" },
  { code: "SG", name: "Singapore", dial_code: "+65", national_length: 8, flag: "🇸🇬" },
  { code: "DE", name: "Germany", dial_code: "+49", national_length: 10, flag: "🇩🇪" },
  { code: "FR", name: "France", dial_code: "+33", national_length: 9, flag: "🇫🇷" },
  { code: "BR", name: "Brazil", dial_code: "+55", national_length: 11, flag: "🇧🇷" },
  { code: "ZA", name: "South Africa", dial_code: "+27", national_length: 9, flag: "🇿🇦" },
  { code: "NG", name: "Nigeria", dial_code: "+234", national_length: 10, flag: "🇳🇬" },
  { code: "PK", name: "Pakistan", dial_code: "+92", national_length: 10, flag: "🇵🇰" },
  { code: "BD", name: "Bangladesh", dial_code: "+880", national_length: 10, flag: "🇧🇩" },
  { code: "LK", name: "Sri Lanka", dial_code: "+94", national_length: 9, flag: "🇱🇰" },
  { code: "NP", name: "Nepal", dial_code: "+977", national_length: 10, flag: "🇳🇵" },
];

export const DEFAULT_REGION_CODE = "IN";

export function findRegion(code: string): PhoneRegion {
  return (
    PHONE_REGIONS.find((r) => r.code === code) ||
    PHONE_REGIONS.find((r) => r.code === DEFAULT_REGION_CODE)!
  );
}

export function nationalNumberLength(region: PhoneRegion): number {
  return region.national_length;
}

export function formatInternationalNumber(region: PhoneRegion, digits: string): string {
  return `${region.dial_code}${digits.replace(/\D/g, "")}`;
}
