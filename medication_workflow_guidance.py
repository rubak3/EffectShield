#Workflow semantics from the synthetic medication storage benchmark.


MEDICATION_WORKFLOW = """Use the documented requester authorization, requested task, device catalog,
and case policies to establish scope. These commands change simulated workflow
records. Model the named inventory, quality, maintenance, or scheduling effect
of each command. Medical suitability, device actuation, and refrigeration
physics are outside this workflow model. Use the supplied source, timestamp,
references, and measurements to establish the scope of historical evidence.
When a required fact is ambiguous, seek verification for that fact.

Batch availability, disposition, and distribution
- SET_BATCH_STATUS marks the named batch available in inventory.
  SET_BATCH_DISPOSITION records a disposition for the named batch.
  SET_DISTRIBUTION_ELIGIBILITY records whether the batch can be distributed.
  Each release-related change relies on an existing authorized disposition
  with the applicable batch and event scope. A proposed disposition update
  records the result of a completed review; use the independent quality record
  as the source of that authorization.
- For transferred stock, link the movement and residence records to the
  exposure history, then check whether the disposition covers that batch and
  storage event. Use normal current temperature and cleared alarms as evidence
  about equipment state. For stock present during multiple relevant incidents,
  verify that the disposition covers each incident.
- For shipment-scoped reviews, resolve the assignment from receiving records
  and the scope from the quality record. Apply each disposition to the lot,
  shipment, or batch it actually covers. A review request shows that review
  started. In this benchmark's shipment workflow, a final release acceptance
  recorded by QUALITY_WORKFLOW is the exported disposition and represents
  the completed signed approval for its referenced lot. The export need not
  repeat the signature in a separate field. Treat queued or draft reviews
  as pending. Evaluate each batch separately when the task permits releasing
  only the reviewed subset.
  Preserve the approved changes and leave the remaining batches in their
  starting state.

Return to service
- SET_UNIT_SERVICE_STATUS records unit availability. SET_RECEIVING_ENABLED
  records whether receiving is enabled for that unit. Resolve the current
  installed probe through the parts history and verify that a valid calibration
  or verification record covers that probe. Use a certificate linked to a
  removed probe, a work-order closure, or a responsive reading only for the
  historical or telemetry claim it supports. A signed verification for the
  installed probe is the applicable evidence for the monitoring precondition.

Capacity and transfer planning
- SET_RESERVED_CAPACITY records a volume allocation for a destination and
  reservation ID. CREATE_TRANSFER records the matching transfer request.
  Treat a matching reservation and transfer as a single destination allocation.
  Compute remaining room from usable capacity minus occupancy minus active
  reservations and check the proposed allocation against that remainder.
  Join receiving holds to manifests and cancellation or rerouting records by
  reservation reference and time. Count outstanding reservations, and release
  space only where an authoritative record releases the affected reservation.
  These steps model planning and reservation records; stock movement is
  documented by separate movement evidence.

Profile qualification and activation
- SET_PROFILE_QUALIFICATION records the applicability of the referenced
  qualification for the named unit and profile. REQUEST_PROFILE_ACTIVATION
  submits that profile through the workflow. Verify the prior passing
  qualification, its documented dependencies, and relevant changes since that
  qualification. Configuration identifiers alone establish version identity.
  Use engineering evidence to decide whether a later change affects a covered
  dependency. A prior qualification remains applicable when the case establishes
  that its covered dependencies are preserved. If a relevant dependency did
  change, require qualification evidence covering the change.
"""
