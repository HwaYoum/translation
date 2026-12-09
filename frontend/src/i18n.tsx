import { createContext, type ReactNode, useContext, useEffect, useMemo, useState } from "react";

export type UiLanguage = "ko" | "en";

export const UI_LANGUAGE_STORAGE_KEY = "litailab-ui-language";

const english: Record<string, string> = {
  "GPU 사용 예약 중": "GPU reserved",
  "GPU 예약 준비 중": "Preparing GPU reservation",
  "GPU 관리자 연결 대기": "Waiting for GPU manager",
  "GPU 사용 대기": "Waiting for GPU",
  "모델 시작 중": "Starting model",
  "동료가 GPU를 사용 중입니다. 작업은 대기열에 보존되고 예약 해제 후 자동 시작됩니다.": "A coworker is using the GPU. Jobs remain queued and start automatically after release.",
  "현재 작업을 마친 뒤 동료의 GPU 예약이 시작됩니다.": "The coworker reservation will begin after the current job finishes.",
  "GPU 관리자에 연결할 수 없습니다. 작업은 실패하지 않고 대기합니다.": "The GPU manager is unavailable. Jobs remain queued instead of failing.",
  "화면 언어": "Interface language",
  "로그인 상태 확인 중": "Checking sign-in status",
  "판결문 추출·교정·번역 시스템": "Judgment extraction, review, and translation system",
  "로그인": "Sign in",
  "회원가입": "Create account",
  "계정 메뉴": "Account menu",
  "아이디": "Username",
  "비밀번호": "Password",
  "초대 코드": "Invitation code",
  "계정 만들기": "Create account",
  "회원가입이 완료되었습니다. 로그인해 주세요.": "Your account has been created. Please sign in.",
  "또는": "or",
  "Google 계정으로 로그인": "Sign in with Google",
  "Google 로그인을 불러오지 못했습니다.": "Google Sign-In could not be loaded.",
  "요청을 처리하지 못했습니다.": "The request could not be completed.",
  "다운로드하지 못했습니다.": "The download could not be completed.",
  "문서 상태를 불러오지 못했습니다.": "The document status could not be loaded.",
  "스웨덴어": "Swedish",
  "영어": "English",
  "한국어": "Korean",
  "PDF를 업로드하지 못했습니다.": "The PDF could not be uploaded.",
  "파일을 불러오지 못했습니다.": "The files could not be loaded.",
  "파일 상태를 갱신하지 못했습니다.": "The file status could not be refreshed.",
  "보관 문서를 불러오지 못했습니다.": "Archived documents could not be loaded.",
  "파일을 삭제하지 못했습니다.": "The files could not be deleted.",
  "보관 원본을 내려받지 못했습니다.": "The archived original could not be downloaded.",
  "추출 대기": "Waiting for extraction",
  "추출 중": "Extracting",
  "추출 완료": "Extraction complete",
  "원문 검토 필요": "Source review required",
  "원문 검토 완료": "Source review complete",
  "번역 대기": "Waiting for translation",
  "번역 중": "Translating",
  "번역 검토 필요": "Translation review required",
  "완료": "Complete",
  "처리 실패": "Processing failed",
  "대기": "Waiting",
  "업로드 중": "Uploading",
  "업로드 완료": "Upload complete",
  "실패": "Failed",
  "파일": "Files",
  "관리자 보관함": "Admin archive",
  "감사 로그": "Audit log",
  "사용자 관리": "User management",
  "사용자 역할과 계정 활성 상태를 관리합니다.": "Manage user roles and account access.",
  "사용자 검색": "Search users",
  "역할": "Role",
  "활성 상태": "Account status",
  "활성": "Active",
  "비활성": "Inactive",
  "활성화": "Activate",
  "비활성화": "Deactivate",
  "가입 시각": "Created at",
  "마지막 로그인": "Last login",
  "계정 제어": "Account control",
  "관리자 권한을 해제하시겠습니까?": "Remove this user's administrator access?",
  "이 사용자를 비활성화하시겠습니까?": "Deactivate this user?",
  "현재 계정": "Current account",
  "사용자 목록을 불러오는 중입니다.": "Loading users.",
  "사용자 목록을 불러오지 못했습니다.": "The user list could not be loaded.",
  "사용자 정보를 변경하지 못했습니다.": "The user could not be updated.",
  "사용자가 없습니다.": "No users found.",
  "감사 로그 상세": "Audit event detail",
  "감사 로그 상세를 불러오지 못했습니다.": "The audit event detail could not be loaded.",
  "감사 로그 상세를 불러오는 중입니다.": "Loading the audit event detail.",
  "감사 로그를 불러오지 못했습니다.": "The audit log could not be loaded.",
  "감사 로그를 불러오는 중입니다.": "Loading the audit log.",
  "감사 로그가 없습니다.": "No audit events.",
  "로그인, 다운로드, 처리 작업 이력을 확인합니다.": "Review sign-in, download, and processing job history.",
  "이벤트 종류": "Event type",
  "문서 UUID": "Document UUID",
  "성공 여부": "Result",
  "전체": "All",
  "성공": "Success",
  "시각": "Timestamp",
  "문서": "Document",
  "프로젝트": "Project",
  "상세": "Detail",
  "이전": "Previous",
  "다음": "Next",
  "닫기": "Close",
  "판결문 번역 작업공간": "Judgment translation workspace",
  "PDF 업로드": "Upload PDF",
  "최근 업로드": "Recent uploads",
  "업로드된 파일이 없습니다.": "No files have been uploaded.",
  "로컬/NAS 문서 저장소": "Local/NAS document storage",
  "파일 목록으로": "Back to files",
  "로그아웃": "Sign out",
  "판결문 추출·교정·번역": "Judgment extraction, review, and translation",
  "PDF를 업로드하면 원본을 안전하게 로컬 저장소에 보관합니다.": "Upload PDFs to keep the originals safely in local storage.",
  "판결문 PDF 업로드": "Upload judgment PDFs",
  "여러 PDF를 선택할 수 있으며 파일별 최대 100MB까지 지원합니다.": "Select multiple PDFs, up to 100 MB per file.",
  "처리 방식": "Processing mode",
  "교정 후 번역": "Review before translation",
  "자동 추출·번역": "Automatic extraction and translation",
  "원문 언어": "Source language",
  "대상 언어": "Target language",
  "파일 선택": "Select files",
  "업로드 목록": "Upload queue",
  "{count}개 파일": "{count} files",
  "재시도": "Retry",
  "추출 재시도": "Retry extraction",
  "최근 파일": "Recent files",
  "최근 업로드한 파일과 현재 처리 상태입니다.": "Recently uploaded files and their current status.",
  "전체 보기": "View all",
  "파일을 불러오는 중입니다.": "Loading files.",
  "아직 업로드된 파일이 없습니다.": "No files have been uploaded yet.",
  "전체 파일": "All files",
  "업로드한 판결문을 검색하고 처리 상태별로 확인합니다.": "Search uploaded judgments and filter by processing status.",
  "파일명 검색": "Search by filename",
  "처리 상태 필터": "Processing status filter",
  "모든 상태": "All statuses",
  "시작일": "Start date",
  "업로드 시작일": "Upload start date",
  "종료일": "End date",
  "업로드 종료일": "Upload end date",
  "선택 삭제 ({count})": "Delete selected ({count})",
  "취소": "Cancel",
  "파일 삭제": "Delete files",
  "조건에 맞는 파일이 없습니다.": "No files match these filters.",
  "현재 목록 전체 선택": "Select all files in the current list",
  "파일명": "Filename",
  "상태": "Status",
  "언어": "Language",
  "페이지": "Pages",
  "업로드 시각": "Uploaded at",
  "{filename} 선택": "Select {filename}",
  "{filename} 작업 화면": "Workspace for {filename}",
  "원본은 로컬/NAS 저장소에 보관됩니다.": "The original is stored in local/NAS storage.",
  "사용자가 삭제한 문서의 NAS 보관 상태를 확인하고 원본을 내려받습니다.": "Review NAS retention for user-deleted documents and download originals.",
  "보관 문서를 불러오는 중입니다.": "Loading archived documents.",
  "보관된 문서가 없습니다.": "No documents are archived.",
  "사용자": "User",
  "삭제 시각": "Deleted at",
  "원본": "Original",
  "관리자 보관": "Admin archive",
  "선택한 파일을 삭제하시겠습니까?": "Delete the selected files?",
  "사용자 화면에서는 복구할 수 없습니다.": "They cannot be restored from the user interface.",
  "원본과 작업 이력은 NAS 및 관리자 보관함에 유지됩니다.": "The originals and work history remain in NAS storage and the admin archive.",
  "관리자 보관 정책을 확인했습니다.": "I have reviewed the admin retention policy.",
  "삭제 중": "Deleting",
  "목록에서 삭제": "Delete from list",
  "문서 작업 단계": "Document workflow",
  "추출 원문": "Extracted source",
  "번역": "Translation",
  "왼쪽 원문 보기": "Source view on the left",
  "동기 스크롤": "Sync scrolling",
  "{language} 번역본": "{language} translation",
  "{language} 기준": "Based on {language}",
  "문서 추출": "Document extraction",
  "문서 번역": "Document translation",
  "진행 중": "In progress",
  "다운로드": "Download",
  "다운로드할 파일": "Files to download",
  "Markdown 옵션": "Markdown options",
  "개별 파일 다운로드": "Download individual files",
  "ZIP 폴더로 다운로드": "Download as ZIP",
  "Markdown에 헤더·푸터 포함": "Include headers and footers in Markdown",
  "새로고침": "Refresh",
  "원본 PDF": "Original PDF",
  "이전 페이지": "Previous page",
  "페이지 번호": "Page number",
  "다음 페이지": "Next page",
  "PDF 축소": "Zoom out PDF",
  "현재 배율": "Current zoom",
  "PDF 확대": "Zoom in PDF",
  "PDF를 불러오는 중입니다.": "Loading PDF.",
  "PDF 미리보기를 불러오지 못했습니다.": "The PDF preview could not be loaded.",
  "추출 블록 {blockId}": "Extracted block {blockId}",
  "검토 완료": "Complete review",
  "번역 전에 검토 완료를 눌러주세요.": "Complete the review before translating.",
  "헤더·푸터 추가 번역을 먼저 완료해 주세요.": "Translate headers and footers before including them.",
  "추출 문단 검색": "Search extracted text",
  "추출 상태 확인 중": "Checking extraction status",
  "추출 상태를 확인하는 중입니다.": "Checking extraction status.",
  "업로드와 작업 등록은 완료되었습니다. 추출 작업자가 처리하면 실제 산출물이 여기에 표시됩니다.": "The upload and job registration are complete. Results will appear here after the extraction worker processes the document.",
  "검색 결과가 없습니다.": "No search results.",
  "블록 유형": "Block type",
  "본문 포함 여부": "Include in document body",
  "본문": "Content",
  "제외": "Exclude",
  "커서에서 나누기": "Split at cursor",
  "다음 문단과 합치기": "Merge with next paragraph",
  "저장": "Save",
  "수정": "Edit",
  "확인": "Confirm",
  "{language} 번역": "{language} translation",
  "새 번역": "New translation",
  "번역 언어를 선택하세요.": "Select a translation language.",
  "검토 완료 후 번역을 시작하세요.": "Complete the review before starting translation.",
  "번역 기준": "Translation source",
  " (기준 언어)": " (source language)",
  "기존 결과 열기": "Open existing result",
  "번역 작업 등록": "Start translation",
  "헤더·푸터 추가 번역": "Translate headers and footers",
  "새 원문으로 다시 번역": "Translate again from updated source",
  "실패 문단 재시도": "Retry failed paragraphs",
  "사용자 수정": "User edited",
  "사용자 확인 필요": "User confirmation required",
  "번역 대기 중": "Waiting for translation",
  "번역 실패": "Translation failed",
  "원문 변경됨": "Source changed",
  "추출 원문 · {language}": "Extracted source · {language}",
  "원본 PDF · {filename}": "Original PDF · {filename}",
  "추출 원문 · reviewed.md": "Extracted source · reviewed.md",
  "추출 원문 · JSON": "Extracted source · JSON",
  "{language} 번역 · Markdown": "{language} translation · Markdown",
  "{language} 번역 · JSON": "{language} translation · JSON"
};

export function resolveUiLanguage(
  savedLanguage: string | null,
  browserLanguage: string
): UiLanguage {
  if (savedLanguage === "ko" || savedLanguage === "en") return savedLanguage;
  return browserLanguage.toLowerCase().startsWith("ko") ? "ko" : "en";
}

export function translate(
  language: UiLanguage,
  text: string,
  values: Record<string, string | number> = {}
) {
  let result = language === "en" ? english[text] ?? text : text;
  for (const [key, value] of Object.entries(values)) {
    result = result.replaceAll(`{${key}}`, String(value));
  }
  return result;
}

interface LanguageContextValue {
  language: UiLanguage;
  setLanguage: (language: UiLanguage) => void;
  t: (text: string, values?: Record<string, string | number>) => string;
}

const LanguageContext = createContext<LanguageContextValue>({
  language: "ko",
  setLanguage: () => undefined,
  t: (text, values) => translate("ko", text, values)
});

export function LanguageProvider({
  children,
  initialLanguage
}: {
  children: ReactNode;
  initialLanguage?: UiLanguage;
}) {
  const [language, setLanguage] = useState<UiLanguage>(() => {
    if (initialLanguage) return initialLanguage;
    if (typeof window === "undefined") return "ko";
    return resolveUiLanguage(
      window.localStorage.getItem(UI_LANGUAGE_STORAGE_KEY),
      window.navigator.language
    );
  });

  useEffect(() => {
    window.localStorage.setItem(UI_LANGUAGE_STORAGE_KEY, language);
    document.documentElement.lang = language;
  }, [language]);

  const value = useMemo<LanguageContextValue>(() => ({
    language,
    setLanguage,
    t: (text, values) => translate(language, text, values)
  }), [language]);

  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>;
}

export function useLanguage() {
  return useContext(LanguageContext);
}

export function LanguageSelect({ className = "" }: { className?: string }) {
  const { language, setLanguage, t } = useLanguage();
  return (
    <label className={className}>
      <span>{t("화면 언어")}</span>
      <select
        aria-label={t("화면 언어")}
        value={language}
        onChange={(event) => setLanguage(event.target.value as UiLanguage)}
      >
        <option value="ko">한국어</option>
        <option value="en">English</option>
      </select>
    </label>
  );
}
