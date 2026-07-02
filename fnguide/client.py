from __future__ import annotations

import base64
import html
import re
import time
import urllib.parse
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import requests
from cryptography.hazmat.backends import default_backend
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding

BASE_URL = "https://www.fnguide.com"
DOWNLOAD_INTERVAL_SECONDS = 1.0

# /bundles/users/login 에 하드코딩된 공개키 (변경 시 재확인 필요)
PUBLIC_KEY = """-----BEGIN PUBLIC KEY-----
MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEAtslz/3S9JOffjEpULeC93
FZAUoS011Mve0Cb/4QD4/mr+KMbDMnbhYPlIfVQBvtz38t7/fessu7mjMt/t9aSNx
LS+cpr496NO9T92YycRfl0VfBIoG5OrC6gMO5/fx7saMHsq8hnq4kOBa5YrT+6/p
MhHSd3N8F8DFZwDLjRGhUmeTiAwvT5xM7I4jwC+G7LTxxlRXmuRzpqg6SPdasDERP
81+rLnmG0SbK/3buemavAOoGrXUjURrgg47bH9J+kNjEzkxdDir/d1KLG3vbWQQX
YMtwpbHl6DEd9kDrg4j00IDnUCIIcgPNAbEvHUOu49uGM5nVzguHc008Jt0eGiQI
DAQAB
-----END PUBLIC KEY-----"""

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/149.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/javascript, */*; q=0.01",
    "Accept-Language": "ko,en;q=0.9,en-US;q=0.8",
    "X-Requested-With": "XMLHttpRequest",
}


def _rsa_encrypt(plain_text: str) -> str:
    """FnGuide login JS의 rsaEncrypt()와 동일: RSA-OAEP + SHA-256."""
    public_key = serialization.load_pem_public_key(
        PUBLIC_KEY.encode("utf-8"),
        backend=default_backend(),
    )
    encrypted = public_key.encrypt(
        plain_text.encode("utf-8"),
        padding.OAEP(
            mgf=padding.MGF1(algorithm=hashes.SHA256()),
            algorithm=hashes.SHA256(),
            label=None,
        ),
    )
    return base64.b64encode(encrypted).decode("utf-8")


def _format_date(value: date) -> str:
    return value.strftime("%Y.%m.%d")


@dataclass
class DownloadResult:
    path: Path | None
    report: dict[str, Any]
    skipped: bool = False
    error: str | None = None


@dataclass
class PdfViewerInfo:
    document_data: str
    document_path_raw: str
    download_filename: str
    has_hidden_document_data: bool = False
    uses_syncfusion_document_path: bool = False
    enable_download: bool | None = None


@dataclass
class ReportSearchParams:
    """GetReports API 검색 파라미터 (브라우저 Network 탭 기준)."""

    est_typ: str = "2"
    action: str = "0"
    period: str = "3"
    from_dt: date | None = None
    to_dt: date | None = None
    excl_blind: str = "false"
    srch_typ: str = "0"
    srch_keyword: str = ""
    srch_code: str = ""
    menu_cd: str = "10"
    cur_page: int = 1
    per_page: int = 15
    ord_col: str = "ANL_DT"
    ord_dir: str = "D"
    use_db: str = "false"

    def __post_init__(self) -> None:
        today = date.today()
        if self.to_dt is None:
            self.to_dt = today
        if self.from_dt is None:
            self.from_dt = today - timedelta(days=90)

    def as_multipart(self) -> dict[str, tuple[None, str]]:
        payload = {
            "estTyp": self.est_typ,
            "action": self.action,
            "period": self.period,
            "fromDt": _format_date(self.from_dt),
            "toDt": _format_date(self.to_dt),
            "exclBlind": self.excl_blind,
            "srchTyp": self.srch_typ,
            "srchKeyword": self.srch_keyword,
            "srchCode": self.srch_code,
            "menuCd": self.menu_cd,
            "curPage": str(self.cur_page),
            "perPage": str(self.per_page),
            "ordCol": self.ord_col,
            "ordDir": self.ord_dir,
            "useDb": self.use_db,
        }
        return {key: (None, value) for key, value in payload.items()}


@dataclass
class FnGuideClient:
    user_id: str
    password: str
    session: requests.Session = field(default_factory=requests.Session, init=False)
    _logged_in: bool = field(default=False, init=False)

    def __post_init__(self) -> None:
        self.session.headers.update(DEFAULT_HEADERS)

    def login(self, force: bool = False) -> None:
        if self._logged_in and not force:
            return

        if force:
            self._logged_in = False

        self.session.get(f"{BASE_URL}/Users/Login")

        login_fields = {
            "loginType": "2" if force else "1",
            "userId": self.user_id.strip(),
            "userPassword": _rsa_encrypt(self.password.strip()),
        }
        response = self.session.post(
            f"{BASE_URL}/Users/UserLogin",
            files={key: (None, value) for key, value in login_fields.items()},
            headers={
                "Referer": f"{BASE_URL}/Users/Login",
                "Origin": BASE_URL,
            },
        )
        response.raise_for_status()
        result = response.json()

        return_code = str(result.get("returnCode", ""))
        if return_code == "80115" or return_code == "80116":
            if not force:
                return self.login(force=True)
            raise RuntimeError("다른 기기 로그인 해제에 실패했습니다.")

        if return_code != "0":
            message = result.get("returnMessage") or result
            raise RuntimeError(f"로그인 실패 (returnCode={return_code}): {message}")

        self._logged_in = True

    def _request(
        self,
        method: str,
        url: str,
        *,
        _retried: bool = False,
        raise_for_status: bool = True,
        **kwargs: Any,
    ) -> requests.Response:
        """401(세션 만료) 시 자동 재로그인 후 1회 재시도합니다."""
        if not self._logged_in:
            self.login()

        response = self.session.request(method, url, **kwargs)
        if response.status_code == 401 and not _retried:
            self._logged_in = False
            self.login(force=True)
            return self._request(
                method,
                url,
                _retried=True,
                raise_for_status=raise_for_status,
                **kwargs,
            )

        if raise_for_status:
            response.raise_for_status()
        return response

    def get_reports(self, params: ReportSearchParams | None = None) -> dict[str, Any]:
        search = params or ReportSearchParams()
        response = self._request(
            "POST",
            f"{BASE_URL}/Research/GetReports",
            files=search.as_multipart(),
            headers={
                "Referer": f"{BASE_URL}/Research/SearchReport",
                "Origin": BASE_URL,
            },
        )
        return response.json()

    def iter_all_reports(
        self,
        params: ReportSearchParams | None = None,
        *,
        max_pages: int | None = None,
    ):
        search = params or ReportSearchParams()
        page = search.cur_page
        pages_fetched = 0

        while True:
            search.cur_page = page
            data = self.get_reports(search)
            reports = extract_report_items(data)
            yield data

            pages_fetched += 1
            if not reports:
                break
            if max_pages is not None and pages_fetched >= max_pages:
                break

            total_pages = _extract_total_pages(data, per_page=search.per_page)
            if total_pages is not None and page >= total_pages:
                break

            page += 1

    def get_pdf_viewer_info(self, rpt_id: str | int) -> PdfViewerInfo:
        """PdfViewer 페이지에서 document 토큰·파일명·다운로드 가능 여부를 추출합니다."""
        response = self._request(
            "GET",
            f"{BASE_URL}/Research/PdfViewer",
            params={"rptId": str(rpt_id)},
            headers={"Referer": f"{BASE_URL}/Research/SearchReport"},
        )
        return _parse_pdf_viewer_page(response.text, rpt_id)

    def download_pdf(
        self,
        rpt_id: str | int,
        dest_path: str | Path,
        *,
        document_data: str | None = None,
        document_path_raw: str | None = None,
        viewer_info: PdfViewerInfo | None = None,
    ) -> Path:
        """RPT_ID로 PDF 파일만 다운로드합니다."""
        if not self._logged_in:
            self.login()

        dest = Path(dest_path)
        if viewer_info is None and document_data is None:
            viewer_info = self.get_pdf_viewer_info(rpt_id)

        if viewer_info is not None:
            document_data = viewer_info.document_data
            document_path_raw = viewer_info.document_path_raw or None
        elif document_data is None:
            raise RuntimeError(f"documentData를 찾을 수 없습니다 (rptId={rpt_id})")

        content = _download_pdf_bytes(
            self,
            rpt_id,
            document_data,
            document_path_raw=document_path_raw,
            enable_download=viewer_info.enable_download if viewer_info else None,
            uses_syncfusion_document_path=(
                viewer_info.uses_syncfusion_document_path if viewer_info else False
            ),
        )

        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest

    def download_pdfs(
        self,
        reports: list[dict[str, Any]],
        output_dir: str | Path,
        *,
        skip_existing: bool = True,
        download_interval: float = DOWNLOAD_INTERVAL_SECONDS,
    ) -> list[DownloadResult]:
        """리포트 목록의 RPT_ID로 PDF를 일괄 다운로드합니다."""
        output = Path(output_dir)
        output.mkdir(parents=True, exist_ok=True)
        results: list[DownloadResult] = []

        for report in reports:
            rpt_id = report.get("RPT_ID")
            if rpt_id is None:
                continue

            filename = _build_pdf_filename(report)
            dest = output / filename
            if skip_existing and dest.exists():
                results.append(
                    DownloadResult(path=dest, report=report, skipped=True),
                )
                continue

            api_called = False
            try:
                api_called = True
                viewer_info = self.get_pdf_viewer_info(rpt_id)

                if viewer_info.download_filename:
                    dest = output / _sanitize_filename(viewer_info.download_filename)
                    if not dest.suffix:
                        dest = dest.with_suffix(".pdf")
                    if skip_existing and dest.exists():
                        results.append(
                            DownloadResult(path=dest, report=report, skipped=True),
                        )
                        continue

                path = self.download_pdf(
                    rpt_id,
                    dest,
                    viewer_info=viewer_info,
                )
                results.append(DownloadResult(path=path, report=report, skipped=False))
            except Exception as exc:
                results.append(
                    DownloadResult(path=None, report=report, error=str(exc)),
                )
            finally:
                if api_called and download_interval > 0:
                    time.sleep(download_interval)

        return results


def _parse_pdf_viewer_page(page: str, rpt_id: str | int) -> PdfViewerInfo:
    document_data, document_path_raw = _extract_document_tokens(page)
    if not document_data:
        raise RuntimeError(f"documentData를 찾을 수 없습니다 (rptId={rpt_id})")

    has_hidden_document_data = bool(
        re.search(
            r'(?:name|id)=["\']documentData["\'][^>]*value=["\'][^"\']+["\']',
            page,
        ),
    )
    config_path_match = re.search(
        r'["\']documentPath["\']\s*:\s*["\']([^"\']*)["\']',
        page,
    )
    config_path = config_path_match.group(1).strip() if config_path_match else ""
    uses_syncfusion_document_path = bool(config_path)

    enable_download: bool | None = None
    enable_match = re.search(
        r'["\']enableDownload["\']\s*:\s*(true|false)',
        page,
        re.IGNORECASE,
    )
    if enable_match:
        enable_download = enable_match.group(1).lower() == "true"

    filename_match = re.search(r'"downloadFileName"\s*:\s*"([^"]+)"', page)
    return PdfViewerInfo(
        document_data=document_data,
        document_path_raw=document_path_raw or "",
        download_filename=filename_match.group(1) if filename_match else str(rpt_id),
        has_hidden_document_data=has_hidden_document_data,
        uses_syncfusion_document_path=uses_syncfusion_document_path,
        enable_download=enable_download,
    )


def _syncfusion_api_headers(rpt_id: str | int) -> dict[str, str]:
    return {
        "Referer": f"{BASE_URL}/Research/PdfViewer?rptId={rpt_id}",
        "Origin": BASE_URL,
        "Content-Type": "application/json; charset=UTF-8",
        "Accept": "application/json, text/javascript, */*; q=0.01",
        "X-Requested-With": "XMLHttpRequest",
        "Sec-Fetch-Dest": "empty",
        "Sec-Fetch-Mode": "cors",
        "Sec-Fetch-Site": "same-origin",
    }


def _extract_pdf_bytes_from_syncfusion_download(response: requests.Response) -> bytes | None:
    if response.content.startswith(b"%PDF"):
        return response.content

    content_type = response.headers.get("Content-Type", "")
    if "pdf" in content_type.lower():
        return response.content

    text = response.text.strip()
    if text.startswith("data:application/pdf;base64,"):
        encoded = text.split(",", 1)[1]
        return base64.b64decode(encoded)

    try:
        payload = response.json()
    except ValueError:
        return None

    if isinstance(payload, str) and payload.startswith("data:application/pdf;base64,"):
        return base64.b64decode(payload.split(",", 1)[1])

    for key in ("data", "document", "file", "pdfData"):
        value = payload.get(key) if isinstance(payload, dict) else None
        if isinstance(value, str) and value.startswith("data:application/pdf;base64,"):
            return base64.b64decode(value.split(",", 1)[1])
    return None


def _try_syncfusion_download(
    client: FnGuideClient,
    rpt_id: str | int,
    document_data: str,
) -> bytes | None:
    headers = _syncfusion_api_headers(rpt_id)
    load_response = client._request(
        "POST",
        f"{BASE_URL}/Research/Load",
        json={
            "action": "Load",
            "document": document_data,
            "isFileName": False,
            "password": "",
            "zoomFactor": 1,
            "elementId": "pdfViewer",
        },
        headers=headers,
        raise_for_status=False,
    )
    if load_response.status_code >= 400:
        return None

    try:
        load_payload = load_response.json()
    except ValueError:
        return None

    hash_id = load_payload.get("hashId")
    if not hash_id:
        return None

    download_response = client._request(
        "POST",
        f"{BASE_URL}/Research/Download",
        json={
            "action": "Download",
            "document": hash_id,
            "hashId": hash_id,
            "isFileName": False,
            "elementId": "pdfViewer",
            "canPrint": False,
            "isAnnotationsExist": False,
            "annotationsPageList": "[]",
            "isFormFieldAnnotationsExist": False,
            "formFieldsPageList": "[]",
            "textMarkupAnnotations": "[]",
            "shapeAnnotations": "[]",
            "freeTextAnnotation": "[]",
        },
        headers=headers,
        raise_for_status=False,
    )
    if download_response.status_code >= 400:
        return None

    return _extract_pdf_bytes_from_syncfusion_download(download_response)


def _extract_document_tokens(page: str) -> tuple[str | None, str | None]:
    document_match = re.search(
        r'(?:name|id)=["\']documentData["\'][^>]*value=["\']([^"\']*)["\']',
        page,
    )
    if document_match and document_match.group(1).strip():
        return html.unescape(document_match.group(1)), None

    path_match = re.search(
        r'["\']documentPath["\']\s*:\s*["\']([^"\']+)["\']',
        page,
    )
    if path_match:
        raw = path_match.group(1)
        return urllib.parse.unquote(raw), raw

    return None, None


def _download_pdf_bytes(
    client: FnGuideClient,
    rpt_id: str | int,
    document_data: str,
    *,
    document_path_raw: str | None = None,
    enable_download: bool | None = None,
    uses_syncfusion_document_path: bool = False,
) -> bytes:
    if enable_download is False:
        raise RuntimeError(
            f"PDF 다운로드가 FnGuide에서 비활성화된 리포트입니다 (rptId={rpt_id}). "
            "웹 뷰어에서는 열람만 가능합니다."
        )

    headers = {
        "Referer": f"{BASE_URL}/Research/PdfViewer?rptId={rpt_id}",
        "Origin": BASE_URL,
    }
    candidates: list[str] = []
    for value in (document_data, document_path_raw):
        if value and value not in candidates:
            candidates.append(value)

    last_error: Exception | None = None
    for candidate in candidates:
        response = client._request(
            "POST",
            f"{BASE_URL}/Research/GetPdfFileForDownload",
            data={"documentData": candidate},
            headers=headers,
            raise_for_status=False,
        )
        if response.status_code >= 400:
            last_error = RuntimeError(
                f"PDF 다운로드 API 거부 (rptId={rpt_id}, status={response.status_code})"
            )
            continue

        if response.content.startswith(b"%PDF"):
            return response.content
        last_error = RuntimeError(f"PDF 다운로드 실패 (rptId={rpt_id})")

    if uses_syncfusion_document_path or enable_download is True:
        syncfusion_bytes = _try_syncfusion_download(client, rpt_id, document_data)
        if syncfusion_bytes is not None:
            return syncfusion_bytes
        last_error = RuntimeError(
            f"Syncfusion PDF 다운로드 실패 (rptId={rpt_id})"
        )

    if last_error is not None:
        raise last_error
    raise RuntimeError(f"PDF 다운로드 실패 (rptId={rpt_id})")


def extract_report_items(data: dict[str, Any]) -> list[dict[str, Any]]:
    """GetReports 응답에서 reports 배열을 추출합니다."""
    if isinstance(data.get("dataSet"), dict):
        reports = data["dataSet"].get("reports")
        if isinstance(reports, list):
            return reports

    for key in ("reports", "list", "rows"):
        value = data.get(key)
        if isinstance(value, list):
            return value
    return []


def _sanitize_filename(name: str) -> str:
    cleaned = re.sub(r'[<>:"/\\|?*]', "_", name).strip().strip(".")
    return cleaned or "report"


def _build_pdf_filename(report: dict[str, Any]) -> str:
    rpt_id = report.get("RPT_ID", "unknown")
    title = report.get("RPT_TITLE") or "report"
    anl_dt = str(report.get("ANL_DT") or "").replace(".", "")
    brokerage = ""
    if isinstance(report.get("BROKERAGE"), dict):
        brokerage = report["BROKERAGE"].get("NAME") or ""

    parts = [part for part in (brokerage, title, anl_dt, str(rpt_id)) if part]
    return _sanitize_filename("_".join(parts)) + ".pdf"


def _extract_total_pages(data: dict[str, Any], *, per_page: int = 15) -> int | None:
    for key in ("totalPage", "totalPages", "TOT_PAGE", "totPage"):
        if key in data and data[key] is not None:
            return int(data[key])

    nested = data.get("data") or data.get("result") or {}
    if isinstance(nested, dict):
        for key in ("totalPage", "totalPages", "TOT_PAGE", "totPage"):
            if key in nested and nested[key] is not None:
                return int(nested[key])

    data_set = data.get("dataSet")
    if isinstance(data_set, dict):
        for key in ("totalPage", "totalPages", "TOT_PAGE", "totPage"):
            if key in data_set and data_set[key] is not None:
                return int(data_set[key])

        search_info = data_set.get("searchInfo")
        if isinstance(search_info, list):
            for item in search_info:
                if not isinstance(item, dict):
                    continue
                total_cnt = item.get("TOTAL_CNT")
                if total_cnt is not None and per_page > 0:
                    total_cnt = int(total_cnt)
                    return (total_cnt + per_page - 1) // per_page

    return None


def _has_reports(data: dict[str, Any]) -> bool:
    return bool(extract_report_items(data))
