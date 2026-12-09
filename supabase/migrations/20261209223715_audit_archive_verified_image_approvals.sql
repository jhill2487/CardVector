-- Preserve distinct audit attribution for machine-compared R2 archive artwork.
alter table public.cv_admin_image_reviews
  drop constraint cv_admin_image_reviews_approval_method_check,
  drop constraint completed_review_requires_reviewer,
  add constraint cv_admin_image_reviews_approval_method_check
    check (approval_method in ('manual','pokewallet_auto','archive_verified')),
  add constraint completed_review_requires_reviewer
    check (review_status='pending_review' or reviewed_by is not null
      or (review_status='approved' and approval_method in ('pokewallet_auto','archive_verified'))),
  add constraint archive_verification_has_evidence
    check (approval_method <> 'archive_verified' or
      (review_status='approved' and reviewed_at is not null
       and candidate_path not ilike 'pokewallet/%'
       and coalesce(notes,'') like '%Exact-printing image comparison%'));

