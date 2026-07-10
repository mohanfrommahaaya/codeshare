export const ACCELERATOR_ALLOWED_EMAILS = [
  'mohan@mahaaya.com',
  'chandra.bhupal@mahaaya.com',
  'neelesh.gaikwad@mahaaya.com',
];

export function canUseAccelerators(email?: string | null): boolean {
  if (!email) return false;
  return ACCELERATOR_ALLOWED_EMAILS.includes(email.toLowerCase());
}
