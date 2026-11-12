import { apiFetch } from "./clients";

export function createPaymentLink(contractId) {
  return apiFetch(`/reconciliation/contracts/${contractId}/payment-link`, {
    method: "POST",
  });
}

export function importTransferFile(file) {
  const body = new FormData();
  body.append("file", file);
  return apiFetch("/reconciliation/import", { method: "POST", body });
}

export function submitTransferNotice(data) {
  return apiFetch("/reconciliation/manual", {
    method: "POST",
    body: JSON.stringify(data),
  });
}

export function confirmTransferNotice(externalId, periodId) {
  return apiFetch("/reconciliation/confirm", {
    method: "POST",
    body: JSON.stringify({ external_id: externalId, period_id: periodId }),
  });
}
