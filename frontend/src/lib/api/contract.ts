import type {
  AuditAction,
  AuditEvent,
  Cohort,
  Consent,
  ConsentInput,
  Device,
  Encounter,
  Escalation,
  ExportFormat,
  Facility,
  PatientSummary,
  FacilityStats,
  Assignment,
  Department,
  DepartmentLoad,
  FacilityChoice,
  Scenario,
  Stability,
  SummaryStatus,
  SyncResult,
  TreatmentOutcome,
  KioskInfo,
  KioskLink,
  ShareLink,
  SharedSummary,
  DirectoryHit,
  Organisation,
  Worker,
  WorkerInput,
  FitnessRecord,
  FitnessStatus,
  NewFacilityInput,
  TokenBoardItem,
  FileObject,
  IntakePayload,
  OtpChallenge,
  OtpVerifyResult,
  Patient,
  PatientCandidate,
  QueueItem,
  Referral,
  RegisterInput,
  Role,
  Reminder,
  RetentionStatus,
  Tokens,
  TriageNote,
  Urgency,
  User,
  VitalsInput,
} from "@/lib/types";

export interface ExportResult {
  filename: string;
  mime: string;
  blob: Blob;
}

/**
 * Every call the frontend makes. `live.ts` maps these onto FastAPI routes under /api/v1;
 * `mock/server.ts` implements them in the browser against synthetic data.
 */
export interface JeeviaApi {
  mode: "mock" | "live";

  // Auth — phone + OTP, PIN, device binding, JWT
  /** A phone number (SMS code) or `{ email }` (email code, when the server offers it). */
  requestOtp(target: string | { phone?: string; email?: string; language?: string }, purpose?: "signin" | "register"): Promise<OtpChallenge>;
  authOptions(): Promise<{ sms: boolean; email: boolean }>;
  emailStart(email: string, language?: string): Promise<OtpChallenge>;
  emailConfirm(challengeId: string, code: string): Promise<User>;
  emailRemove(): Promise<User>;
  /** `purpose: "register"` refuses numbers that already have an account (never signs them in). */
  verifyOtp(challengeId: string, code: string, purpose?: "signin" | "register"): Promise<OtpVerifyResult>;
  register(input: RegisterInput): Promise<{ tokens: Tokens; user: User }>;
  /** Second factor after OTP for staff and employers. */
  verifyPin(pinToken: string, pin: string): Promise<{ tokens: Tokens; user: User }>;
  setupPin(pinToken: string, pin: string): Promise<{ tokens: Tokens; user: User }>;
  forgotPin(pinToken: string): Promise<OtpVerifyResult>;
  changePin(currentPin: string, newPin: string): Promise<void>;
  resetStaffPin(userId: string): Promise<void>;
  me(): Promise<User>;
  updateMe(patch: { language?: string }): Promise<User>;
  logout(): Promise<void>;

  // Devices (kiosk binding)
  listDevices(): Promise<Device[]>;
  bindDevice(label: string, deviceId: string): Promise<Device>;
  revokeDevice(id: string): Promise<void>;

  // Facilities
  listFacilities(): Promise<Facility[]>;
  getFacility(id: string): Promise<Facility>;
  updateFacility(id: string, patch: Partial<Facility>): Promise<Facility>;
  facilityStats(id: string): Promise<FacilityStats>;

  facilityTokens(id: string): Promise<TokenBoardItem[]>;

  // Public kiosk links
  listKioskLinks(): Promise<KioskLink[]>;
  createKioskLink(label: string): Promise<KioskLink>;
  revokeKioskLink(id: string): Promise<void>;
  kioskInfo(code: string): Promise<KioskInfo>;
  /** Starts a kiosk session for this browser tab (role = kiosk, intake-only). */
  kioskSession(code: string, deviceId: string): Promise<{ tokens: Tokens; user: User }>;
  kioskIdentify(patientCode: string, phone: string): Promise<Patient>;

  // QR summary links (referral hand-off)
  createShare(encounterId: string, hours: number, purpose?: ShareLink["purpose"]): Promise<ShareLink>;
  listShares(encounterId: string): Promise<ShareLink[]>;
  revokeShare(id: string): Promise<void>;
  shareMeta(token: string): Promise<{ facility_name: string; purpose: string; expires_at: string }>;
  openShare(token: string, accessCode: string): Promise<SharedSummary>;

  // National facility directory (public, used at sign-up)
  searchDirectory(q: string, state?: string | null): Promise<DirectoryHit[]>;
  directoryStates(): Promise<{ state: string; facilities: number }[]>;

  // Organisations (employer portal)
  myOrganisation(): Promise<{ organisation: Organisation; facilities: Facility[] }>;
  updateOrganisation(patch: Partial<Pick<Organisation, "name" | "registration_no" | "address" | "contact_phone">>): Promise<Organisation>;
  addOrganisationFacility(input: NewFacilityInput): Promise<Facility>;
  listWorkers(): Promise<Worker[]>;
  addWorker(input: WorkerInput): Promise<Worker>;
  importWorkers(csv: string): Promise<{ created: number; updated: number; errors: string[] }>;
  removeWorker(employeeCode: string): Promise<void>;

  // Occupational fitness (doctor)
  recordFitness(encounterId: string, input: { status: FitnessStatus; restrictions?: string | null; valid_until?: string | null }): Promise<FitnessRecord>;

  // Staff and identity management
  updateUser(id: string, patch: { role?: Role; is_active?: boolean; department_id?: string | null; shift_start?: string | null; shift_end?: string | null }): Promise<User>;
  /** Supervisor: approve (or decline) a staff member who asked to join this facility. */
  approveStaff(id: string, approve: boolean): Promise<User>;
  /** Employer: staff at the organisation's workplaces, and approval of new joiners. */
  listOrgStaff(): Promise<User[]>;
  approveOrgStaff(id: string, approve: boolean): Promise<User>;
  correctPatient(id: string, patch: Partial<Pick<Patient, "name" | "age" | "sex" | "phone" | "language" | "village">>): Promise<Patient>;

  // Users
  listUsers(): Promise<User[]>;
  setDuty(userId: string, onDuty: boolean): Promise<User>;
  addObservations(encounterId: string, input: { vitals?: VitalsInput | null; note?: string | null }): Promise<Encounter>;

  // Patients
  searchPatients(q: string): Promise<PatientCandidate[]>;
  getPatient(id: string): Promise<Patient>;
  /** A patient registered at another facility also needs their mobile number (`phone`). */
  getPatientByCode(code: string, phone?: string): Promise<Patient>;
  createPatient(input: Omit<Patient, "id" | "code" | "created_at">): Promise<Patient>;
  patientEncounters(patientId: string): Promise<Encounter[]>;

  // Consent
  captureConsent(input: ConsentInput): Promise<Consent>;

  // Encounters + triage review
  submitIntake(payload: IntakePayload): Promise<Encounter>;
  /** `mine`: only patients assigned to me; `departmentId`: one department. */
  queue(facilityId: string, opts?: { mine?: boolean; departmentId?: string | null }): Promise<QueueItem[]>;
  getEncounter(id: string): Promise<Encounter>;
  confirmEncounter(id: string): Promise<Encounter>;
  editNote(id: string, note: Partial<TriageNote>): Promise<Encounter>;
  overrideUrgency(id: string, to: Urgency, category: string, reason: string): Promise<Encounter>;
  setReferralNeeded(id: string, needed: boolean): Promise<Encounter>;
  exportEncounter(id: string, format: ExportFormat): Promise<ExportResult>;

  // Escalations
  escalate(encounterId: string, toRole: Escalation["to_role"], reason: string): Promise<Escalation>;
  listEscalations(status?: Escalation["status"]): Promise<Escalation[]>;
  acknowledgeEscalation(id: string, note: string): Promise<Escalation>;

  // Referrals
  createReferral(
    encounterId: string,
    input: Pick<Referral, "destination" | "specialty" | "reason" | "transport" | "note_text"> & { to_facility_id?: string | null; to_department_code?: string | null },
  ): Promise<Referral>;
  /** Outgoing: sent by this facility (doctors). Incoming: sent to this facility. */
  listReferrals(direction?: "outgoing" | "incoming"): Promise<Referral[]>;
  referralByCode(code: string): Promise<Referral>;
  /** Receiving facility: opens a new visit for the referred patient and puts them in the queue. */
  acceptReferral(code: string, departmentCode?: string | null): Promise<Encounter>;

  // Departments and smart routing
  listDepartments(): Promise<Department[]>;
  departmentCatalog(): Promise<{ code: string; name: string; kind: string }[]>;
  addDepartment(code: string, name?: string): Promise<Department>;
  updateDepartment(id: string, patch: { name?: string; active?: boolean }): Promise<Department>;
  departmentLoad(): Promise<DepartmentLoad[]>;
  assignEncounter(id: string, input: { department_id?: string | null; doctor_id?: string | null; nurse_id?: string | null; reason: string }): Promise<Encounter>;
  assignmentHistory(id: string): Promise<Assignment[]>;

  // Consultation and treatment (doctor)
  startConsultation(id: string): Promise<Encounter>;
  recordTreatment(id: string, input: { diagnosis?: string | null; treatment?: string | null; outcome: TreatmentOutcome; stability: Stability; follow_up_on?: string | null; notes?: string | null }): Promise<Encounter>;

  // Doctor-queue summaries (batches; never set urgency)
  summaryStatus(scope?: "mine" | "facility"): Promise<SummaryStatus>;
  runSummaries(scope?: "mine" | "facility"): Promise<SummaryStatus>;

  // Intake scenarios, patient booking, reusable documents, offline batch sync
  scenarios(): Promise<Scenario[]>;
  chooseFacilities(q: { district?: string | null; state?: string | null; lat?: number | null; lon?: number | null }): Promise<FacilityChoice[]>;
  updateMyProfile(patch: { district?: string | null; state?: string | null; pincode?: string | null; village?: string | null; age?: number | null; sex?: "F" | "M" | "O" | null }): Promise<Patient>;
  recentDocuments(patientId: string): Promise<FileObject[]>;
  syncIntakes(items: { client_ref: string; new_patient?: Omit<Patient, "id" | "code" | "created_at"> | null; patient_id?: string | null; consent: Omit<ConsentInput, "patient_id">; intake: Record<string, unknown> }[]): Promise<SyncResult[]>;

  // Files
  /** `sampleKey` marks one of the bundled synthetic reports so OCR crops can be generated. */
  uploadFile(file: File, kind: FileObject["kind"], encounterId?: string | null, sampleKey?: string | null): Promise<FileObject>;
  getFile(id: string): Promise<FileObject>;
  /** Text read from a report on this device (OCR) or typed in; the visit's lab values and brief are redone. */
  saveReportText(id: string, text: string, engine: "device-ocr" | "typed"): Promise<FileObject>;
  patientSummary(encounterId: string, lang?: string): Promise<PatientSummary>;

  // Audit
  listAudit(filter?: { action?: AuditAction | ""; q?: string }): Promise<AuditEvent[]>;
  verifyAudit(): Promise<{ ok: boolean; checked: number; broken_at: number | null }>;
  exportAuditCsv(): Promise<ExportResult>;

  // Privacy / retention (purge job itself is owned by the ML/data track)
  retentionStatus(): Promise<RetentionStatus>;

  // Patient self-service (triage status is stripped server-side for this role)
  myRecord(): Promise<{ patient: Patient; encounters: Encounter[]; reminders: Reminder[] }>;

  // Employer — fitness status and cohort only, never records
  listCohorts(): Promise<Cohort[]>;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}
