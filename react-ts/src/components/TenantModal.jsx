import { useRef, useState } from "react"
import { createTenant } from "../api/person"
import FeedbackModal from "./FeedbackModal"

export default function TenantModal({ onClose, onSave }) {
  const [formData, setFormData] = useState({ name: "", phone: "", email: "", cuit: "" })
  const [error, setError] = useState("")
  const [saving, setSaving] = useState(false)
  const [feedback, setFeedback] = useState(null)
  const [formVisible, setFormVisible] = useState(true)
  const [createdTenant, setCreatedTenant] = useState(null)
  const createdRef = useRef(null)

  const handleChange = (e) => {
    setFormData({ ...formData, [e.target.name]: e.target.value })
  }

  const handleSubmit = async () => {
    if (!formData.name || !formData.phone || !formData.email) {
      setError("Completá todos los campos")
      return
    }
    try {
      setSaving(true)
      setError("")
      const created = await createTenant(formData)
      createdRef.current = created
      setCreatedTenant(created)
      setFormVisible(false)
      setFeedback({
        variant: "success",
        title: "Inquilino creado",
        message: "El inquilino se creó correctamente.",
      })
    } catch (e) {
      console.error(e)
      setFormVisible(false)
      setFeedback({
        variant: "danger",
        title: "Error",
        message: e.message || "Error al crear el inquilino",
      })
    } finally {
      setSaving(false)
    }
  }

  const closeFeedback = () => {
    const variant = feedback?.variant
    setFeedback(null)
    if (variant === "danger") {
      setFormVisible(true)
    } else {
      onSave(createdRef.current || createdTenant)
      onClose()
    }
  }

  return (
    <>
    {formVisible && (
  <div className="modal show d-block" tabIndex="-1" style={{ backgroundColor: 'rgba(0,0,0,0.5)', zIndex: 1960 }}>
    <div className="modal-dialog modal-dialog-centered">
      <div className="modal-content">
        <div className="modal-header bg-light">
          <h5 className="modal-title fw-bold">Nuevo Inquilino</h5>
          <button 
            type="button" 
            className="btn-close" 
            onClick={onClose}
            aria-label="Close"
          ></button>
        </div>
        
        <div className="modal-body p-4">
          {error && <div className="alert alert-danger">{error}</div>}
          <div className="mb-3">
            <label htmlFor="tenantName" className="form-label">Nombre completo</label>
            <input 
              id="tenantName"
              className="form-control form-control-lg" 
              name="name" 
              placeholder="Ej: María González" 
              onChange={handleChange}
            />
          </div>
          
          <div className="mb-3">
            <label htmlFor="tenantPhone" className="form-label">Teléfono</label>
            <input 
              id="tenantPhone"
              className="form-control" 
              name="phone" 
              placeholder="Ej: 351-765-4321" 
              onChange={handleChange}
            />
          </div>
          
          <div className="mb-3">
            <label htmlFor="tenantEmail" className="form-label">Email</label>
            <input 
              id="tenantEmail"
              className="form-control" 
              name="email" 
              type="email"
              placeholder="Ej: inquilino@email.com" 
              onChange={handleChange}
            />
          </div>

          <div className="mb-3">
            <label htmlFor="tenantCuit" className="form-label">CUIT</label>
            <input
              id="tenantCuit"
              className="form-control"
              name="cuit"
              placeholder="Ej: 27-34821139-6"
              onChange={handleChange}
            />
            <div className="form-text">Sirve para reconocer la transferencia si el motivo queda en Varios.</div>
          </div>
        </div>
        
        <div className="modal-footer border-top-0">
          <button 
            className="btn btn-outline-secondary px-4" 
            onClick={onClose}
            disabled={saving}
          >
            Cancelar
          </button>
          <button 
            className="btn btn-primary px-4" 
            onClick={handleSubmit}
            disabled={saving}
          >
            {saving ? "Guardando..." : "Guardar Inquilino"}
          </button>
        </div>
      </div>
    </div>
  </div>
    )}
    <FeedbackModal
      show={!!feedback}
      variant={feedback?.variant}
      title={feedback?.title}
      message={feedback?.message}
      onClose={closeFeedback}
    />
    </>
  )
}
