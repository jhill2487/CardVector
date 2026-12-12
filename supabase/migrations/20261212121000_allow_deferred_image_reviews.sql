-- Extend the private review queue without altering any existing decision,
-- image path, grants, or catalog synchronization rules.
alter table public.cv_admin_image_reviews
  drop constraint cv_admin_image_reviews_review_status_check,
  add constraint cv_admin_image_reviews_review_status_check
    check (review_status in ('approved','rejected','keep_missing','pending_review','deferred')
      and (review_status <> 'deferred' or candidate_path is not null));
