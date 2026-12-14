// Razorpay Checkout: create order on the tenant API, open checkout, verify the HMAC signature server-side.
import type { Api } from "./api";

type CheckoutResponse = { razorpay_order_id: string; razorpay_payment_id: string; razorpay_signature: string };
type RazorpayCtor = new (options: Record<string, unknown>) => { open: () => void };

function loadScript(): Promise<RazorpayCtor> {
  const w = window as unknown as { Razorpay?: RazorpayCtor };
  if (w.Razorpay) return Promise.resolve(w.Razorpay);
  return new Promise((resolve, reject) => {
    const s = document.createElement("script");
    s.src = "https://checkout.razorpay.com/v1/checkout.js";
    s.onload = () => (w.Razorpay ? resolve(w.Razorpay) : reject(new Error("Payment service unavailable.")));
    s.onerror = () => reject(new Error("Payment service unavailable."));
    document.body.appendChild(s);
  });
}

export async function payWithRazorpay(
  api: Api,
  opts: { keyId: string; amountRupees: number; description: string; appName: string; email: string; notes: Record<string, string> },
): Promise<{ paymentId: string; orderId: string }> {
  if (!opts.keyId) throw new Error("Online payments are not enabled for this business yet.");
  const order = await api.createPaymentOrder(Math.round(opts.amountRupees * 100), opts.notes);
  const Razorpay = await loadScript();
  const response = await new Promise<CheckoutResponse>((resolve, reject) => {
    new Razorpay({
      key: order.keyId || opts.keyId,
      order_id: order.orderId,
      amount: order.amount,
      currency: order.currency || "INR",
      name: opts.appName,
      description: opts.description,
      prefill: { email: opts.email },
      handler: resolve,
      modal: { ondismiss: () => reject(new Error("Payment was cancelled.")) },
    }).open();
  });
  await api.verifyPayment({
    orderId: response.razorpay_order_id,
    paymentId: response.razorpay_payment_id,
    signature: response.razorpay_signature,
  });
  return { paymentId: response.razorpay_payment_id, orderId: response.razorpay_order_id };
}
