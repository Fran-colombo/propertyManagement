import { apiFetch } from "./clients";

export async function sellProperty(propertyId, data) {
  return await apiFetch(`/properties/${propertyId}/sell`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function getSales({
  page = 1,
  pageSize = 20,
  q,
  status,
  keepManaging,
  month,
  collect,
} = {}) {
  const params = new URLSearchParams();
  params.set("page", String(page));
  params.set("page_size", String(pageSize));
  if (q) params.set("q", q);
  if (status) params.set("status", status);
  if (keepManaging) params.set("keep_managing", keepManaging);
  if (month) params.set("month", month);
  if (collect) params.set("collect", collect);
  return await apiFetch(`/sales/?${params.toString()}`);
}

export async function getSalesSummary() {
  return await apiFetch("/sales/summary");
}

export async function getSale(saleId) {
  return await apiFetch(`/sales/${saleId}`);
}

export async function collectSaleInstallment(saleId, installmentId, data) {
  return await apiFetch(`/sales/${saleId}/installments/${installmentId}/pay`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function uploadSaleDocument(saleId, file) {
  const form = new FormData();
  form.append("document", file);
  return await apiFetch(`/sales/${saleId}/document`, {
    method: "POST",
    body: form,
  });
}

export async function updateSaleBuyerContact(saleId, data) {
  return await apiFetch(`/sales/${saleId}/buyer-contact`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function updateSaleInstallment(saleId, installmentId, data) {
  return await apiFetch(`/sales/${saleId}/installments/${installmentId}`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function shiftSaleDueDates(saleId, months) {
  return await apiFetch(`/sales/${saleId}/shift-due-dates`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ months }),
  });
}

export async function addSaleInstallment(saleId, data) {
  return await apiFetch(`/sales/${saleId}/installments`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function deleteSaleInstallment(saleId, installmentId) {
  return await apiFetch(`/sales/${saleId}/installments/${installmentId}`, {
    method: "DELETE",
  });
}
