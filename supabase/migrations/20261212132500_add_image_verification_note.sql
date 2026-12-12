-- A user's private verification request is separate from the image-source
-- audit notes. Keep this field under the existing admin-only review policies.
alter table public.cv_admin_image_reviews
  add column verification_note text
  check (char_length(verification_note) <= 500);
