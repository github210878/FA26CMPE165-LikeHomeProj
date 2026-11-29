"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/components/AuthProvider";
import { ApiError } from "@/lib/api";
import type { HotelRevalidationResponse } from "@/lib/api-types";
import { paymentHref } from "@/lib/payment";
import { getMyRewardHistory } from "@/lib/rewards";
import { createBookingSubmissionGuard, revalidateHotel, submitAcceptedQuote } from "@/lib/checkout";
import type { CheckoutSelection } from "@/lib/checkout-selection";
import { checkoutPriceBreakdown } from "@/lib/checkout-pricing";
import { normalizedGuestInformation, validateGuestInformation, type GuestInformation, type GuestInformationErrors } from "@/lib/guest-information";
import { CheckoutSkeleton, SessionLoadingSkeleton } from "@/components/LoadingSkeletons";

type Phase = "loading" | "ready" | "unavailable" | "provider-error" | "error" |
  "submitting" | "conflict" | "overlap" | "booking-error" | "success";
type RewardBalanceState =
  | { kind: "loading" }
  | { kind: "ready"; points: number }
  | { kind: "error" };

const dollars = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const pointsFormat = new Intl.NumberFormat("en-US");

export default function CheckoutExperience({ selection }: { selection: CheckoutSelection | null }) {
  const router = useRouter();
  const { status: sessionStatus, invalidateSession } = useAuth();
  const [phase, setPhase] = useState<Phase>("loading");
  const [quote, setQuote] = useState<HotelRevalidationResponse | null>(null);
  const [notice, setNotice] = useState("");
  const [bookingError, setBookingError] = useState("");
  const [guest, setGuest] = useState<GuestInformation>({ guest_full_name: "", guest_email: "" });
  const [guestErrors, setGuestErrors] = useState<GuestInformationErrors>({});
  const [rewardBalance, setRewardBalance] = useState<RewardBalanceState>({ kind: "loading" });
  const [redemptionRequested, setRedemptionRequested] = useState(false);
  const initialRequest = useRef<{ key: string; promise: Promise<HotelRevalidationResponse> } | null>(null);
  const submissionGuard = useRef(createBookingSubmissionGuard());
  const refreshing = useRef(false);
  const overlapHeading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    if (phase === "overlap") overlapHeading.current?.focus();
  }, [phase]);

  useEffect(() => {
    if (sessionStatus !== "authenticated") return;
    let active = true;
    getMyRewardHistory().then((rewards) => {
      if (active) setRewardBalance({ kind: "ready", points: rewards.reward_points });
    }).catch((error: unknown) => {
      if (!active) return;
      if (error instanceof ApiError && error.status === 401) {
        invalidateSession();
        router.replace("/login");
        return;
      }
      setRewardBalance({ kind: "error" });
    });
    return () => { active = false; };
  }, [sessionStatus, invalidateSession, router]);

  const handleQuoteFailure = useCallback((error: unknown) => {
    setQuote(null);
    if (error instanceof ApiError && error.status === 401) {
      invalidateSession();
      router.replace("/login");
      return;
    }
    if (error instanceof ApiError && error.status === 409) {
      setPhase("unavailable");
    } else if (error instanceof ApiError && [500, 502, 504].includes(error.status)) {
      setPhase("provider-error");
    } else {
      setPhase("error");
    }
  }, [invalidateSession, router]);

  useEffect(() => {
    if (sessionStatus === "unauthenticated") {
      const returnTo = `${window.location.pathname}${window.location.search}`;
      router.replace(`/login?next=${encodeURIComponent(returnTo)}`);
      return;
    }
    if (sessionStatus !== "authenticated" || !selection) return;

    let active = true;
    const key = JSON.stringify(selection);
    if (!initialRequest.current || initialRequest.current.key !== key) {
      initialRequest.current = { key, promise: revalidateHotel(selection) };
    }
    const request = initialRequest.current.promise;
    request.then((current) => {
      if (!active) return;
      setQuote(current);
      setPhase("ready");
    }).catch((error: unknown) => {
      if (!active) return;
      handleQuoteFailure(error);
    });
    return () => { active = false; };
  }, [sessionStatus, selection, router, handleQuoteFailure]);

  async function refreshQuote() {
    if (!selection || refreshing.current) return;
    refreshing.current = true;
    setQuote(null);
    setPhase("loading");
    try {
      const current = await revalidateHotel(selection);
      setQuote(current);
      setNotice("");
      setPhase("ready");
    } catch (error: unknown) {
      handleQuoteFailure(error);
    } finally {
      refreshing.current = false;
    }
  }

  async function confirmBooking() {
    if (!selection || !quote || phase !== "ready") return;
    const errors = validateGuestInformation(guest);
    setGuestErrors(errors);
    if (Object.keys(errors).length > 0 || !submissionGuard.current.tryStart()) return;
    setBookingError("");
    setPhase("submitting");
    let hadQuoteConflict = false;
    try {
      const result = await submitAcceptedQuote(selection, quote, normalizedGuestInformation(guest), () => {
        hadQuoteConflict = true;
        setQuote(null);
        setNotice("");
        setPhase("conflict");
      });
      if (result.kind === "created") {
        setPhase("success");
        router.replace(`${paymentHref(result.booking.payment_id)}${redemptionRequested ? "?redeem=1" : ""}`);
      } else {
        setQuote(result.quote);
        setNotice("The quote changed while you were confirming. Review this current quote and confirm again.");
        setPhase("ready");
      }
    } catch (error: unknown) {
      if (error instanceof ApiError && error.status === 401) {
        invalidateSession();
        router.replace("/login");
      } else if (hadQuoteConflict) {
        handleQuoteFailure(error);
      } else if (error instanceof ApiError && error.status === 400) {
        setPhase("overlap");
      } else {
        setBookingError("We could not create the booking. No booking success was confirmed. Please try again.");
        setPhase("booking-error");
      }
    } finally {
      submissionGuard.current.finish();
    }
  }

  if (sessionStatus === "restoring") {
    return <SessionLoadingSkeleton />;
  }
  if (sessionStatus === "unauthenticated") {
    return <p role="status" className="mt-8 text-slate-700">Taking you to sign in…</p>;
  }
  if (!selection) {
    return <div className="mt-8 rounded-lg border border-amber-200 bg-amber-50 p-5 text-amber-950">
      <p>Choose a stay from search to continue checkout.</p>
      <Link href="/search" className="mt-3 inline-block font-medium text-teal-700 underline">Return to search</Link>
    </div>;
  }
  if (phase === "loading" || phase === "conflict") {
    return <CheckoutSkeleton label={phase === "conflict" ? "The quote changed. Checking the current rate" : undefined} />;
  }
  if (phase === "unavailable") {
    return <div role="alert" className="mt-8 rounded-lg border border-amber-200 bg-amber-50 p-5 text-amber-950">
      <p>This stay is no longer available at a usable rate. Please search again.</p>
      <Link href="/search" className="mt-3 inline-block font-medium text-teal-700 underline">Return to search</Link>
    </div>;
  }
  if (phase === "provider-error" || phase === "error") {
    return <div role="alert" className="mt-8 rounded-lg border border-red-200 bg-red-50 p-5 text-red-900">
      <p>{phase === "provider-error"
        ? "The hotel rate service is unavailable right now. Please try again later."
        : "We could not load a valid quote for this stay. Please try again or search again."}</p>
      <button type="button" onClick={() => void refreshQuote()} className="mt-3 min-h-11 font-medium text-teal-700 underline">Retry quote</button>
      <Link href="/search" className="ml-5 inline-block font-medium text-teal-700 underline">Return to search</Link>
    </div>;
  }
  if (phase === "success") {
    return <p role="status" className="mt-8 text-slate-700">Opening payment review…</p>;
  }
  if (phase === "overlap") {
    const searchParams = new URLSearchParams({ destination: selection.q, guests: String(selection.adults) });
    return <section aria-labelledby="booking-overlap-heading" className="mt-8 rounded-2xl border border-amber-200 bg-amber-50 p-5 sm:p-8">
      <h2 id="booking-overlap-heading" ref={overlapHeading} tabIndex={-1} className="text-xl font-semibold text-amber-950 focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-teal-700">
        These dates overlap another booking
      </h2>
      <p className="mt-3 leading-7 text-amber-950">You already have a booking during part or all of {selection.check_in_date} to {selection.check_out_date}. LikeHome does not allow overlapping stays for the same account, even at different hotels.</p>
      <p className="mt-3 text-sm leading-6 text-amber-950">This reservation was not created. Your existing bookings are unchanged. Choose dates outside your booked stay, or review your bookings before continuing.</p>
      <div className="mt-6 flex flex-col gap-3 sm:flex-row sm:items-center">
        <Link href={`/search?${searchParams}`} className="primary-button text-center focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700">Choose different dates</Link>
        <Link href="/my-bookings" className="inline-flex min-h-12 items-center justify-center rounded-xl border border-teal-700 px-5 font-semibold text-teal-800 hover:bg-white focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-teal-700">View my bookings</Link>
      </div>
    </section>;
  }
  if (!quote) return null;
  const priceBreakdown = checkoutPriceBreakdown(quote);
  const requiredRewardPoints = Math.round(quote.likehome_payment_amount * 100);

  return <div className="mt-8 space-y-6">
    <div className="grid gap-4 rounded-lg border border-slate-200 bg-white p-5 sm:grid-cols-2 sm:p-6">
      <h2 className="text-xl font-semibold text-slate-950 sm:col-span-2">Primary guest details</h2>
      <div>
        <label htmlFor="guest-full-name" className="block text-sm font-medium text-slate-800">Full name</label>
        <input id="guest-full-name" name="guest_full_name" type="text" autoComplete="name" required maxLength={100}
          value={guest.guest_full_name} onChange={(event) => { setGuest((current) => ({ ...current, guest_full_name: event.target.value })); setGuestErrors((current) => ({ ...current, guest_full_name: undefined })); }}
          aria-invalid={Boolean(guestErrors.guest_full_name)} aria-describedby={guestErrors.guest_full_name ? "guest-full-name-error" : undefined}
          className="mt-2 min-h-11 w-full rounded-md border border-slate-300 px-3 text-slate-950" />
        {guestErrors.guest_full_name && <p id="guest-full-name-error" className="mt-1 text-sm text-red-700">{guestErrors.guest_full_name}</p>}
      </div>
      <div>
        <label htmlFor="guest-email" className="block text-sm font-medium text-slate-800">Email address</label>
        <input id="guest-email" name="guest_email" type="email" autoComplete="email" required maxLength={100}
          value={guest.guest_email} onChange={(event) => { setGuest((current) => ({ ...current, guest_email: event.target.value })); setGuestErrors((current) => ({ ...current, guest_email: undefined })); }}
          aria-invalid={Boolean(guestErrors.guest_email)} aria-describedby={guestErrors.guest_email ? "guest-email-error" : undefined}
          className="mt-2 min-h-11 w-full rounded-md border border-slate-300 px-3 text-slate-950" />
        {guestErrors.guest_email && <p id="guest-email-error" className="mt-1 text-sm text-red-700">{guestErrors.guest_email}</p>}
      </div>
    </div>
    <section aria-labelledby="reward-redemption-heading" className="border-y border-slate-200 py-5">
      <h2 id="reward-redemption-heading" className="text-lg font-semibold text-slate-950">Reward points</h2>
      {rewardBalance.kind === "loading" && <p role="status" className="mt-2 text-sm text-slate-600">Loading your reward point balance…</p>}
      {rewardBalance.kind === "error" && <p role="status" className="mt-2 text-sm text-slate-600">Your reward point balance is unavailable. You can continue booking without requesting redemption.</p>}
      <p className="mt-3 rounded-lg bg-slate-50 p-3 text-sm text-slate-700">
        Redeeming this stay requires <span className="font-semibold tabular-nums">{pointsFormat.format(requiredRewardPoints)} points</span> to cover the full payment of {dollars.format(quote.likehome_payment_amount)}.
      </p>
      {rewardBalance.kind === "ready" && <>
        <p className="mt-2 text-sm text-slate-700">Available balance: <span className="font-semibold tabular-nums">{pointsFormat.format(rewardBalance.points)} points</span></p>
        <label className="mt-3 flex items-start gap-3 text-sm leading-6 text-slate-700">
          <input
            type="checkbox"
            checked={redemptionRequested}
            disabled={rewardBalance.points < requiredRewardPoints || phase !== "ready"}
            onChange={(event) => setRedemptionRequested(event.target.checked)}
            className="mt-1 size-4 accent-teal-700"
          />
          <span>Request reward redemption for this stay</span>
        </label>
        {rewardBalance.points >= requiredRewardPoints ? (
          <p className="mt-2 text-sm text-slate-700">
            Preview: {pointsFormat.format(rewardBalance.points - requiredRewardPoints)} points will remain after redemption.
          </p>
        ) : (
          <p role="status" className="mt-2 text-sm text-amber-800">
            You need {pointsFormat.format(requiredRewardPoints)} points but have {pointsFormat.format(rewardBalance.points)}. You need {pointsFormat.format(requiredRewardPoints - rewardBalance.points)} more points to redeem this stay.
          </p>
        )}
      </>}
      <p className="mt-2 text-sm text-slate-600">This requested stay redemption is applied when you confirm payment. The payment must be fully covered by your available reward points.</p>
    </section>
    {quote.price_changed === true && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-amber-950">
      The current price has changed since your search. Review the updated quote below.
    </p>}
    {notice && <p role="alert" className="rounded-lg border border-amber-200 bg-amber-50 p-4 text-amber-950">{notice}</p>}
    <div className="rounded-lg border-4 border-double border-slate-200 bg-white p-5 sm:p-6">

      <div className="my-8 text-center text-slate-700">
      <h2 className="text-xl font-semibold text-slate-950">{quote.hotel_name}</h2>
      <p className="mt-2 text-sm text-slate-700">Lowest eligible provider rate for this property and stay</p>
      </div>

      <div className="border-dashed border-t border-slate-200 pt-4 sm:col-span-2"></div>
      <h2 className="text-xl font-semibold text-slate-950"> Booking Details</h2>
      <div className="mt-6 grid gap-4 text-sm text-slate-700 sm:grid-cols-2">
        
        <div><dt className="font-medium text-slate-950">Check-in</dt><dd>{quote.check_in_date}</dd></div>
        <div><dt className="font-medium text-slate-950">Check-out</dt><dd>{quote.check_out_date}</dd></div>
        <div><dt className="font-medium text-slate-950">Nights</dt><dd>{quote.number_of_nights}</dd></div>
        <div><dt className="font-medium text-slate-950">Guests</dt><dd>{quote.adults} adults, {quote.children} children</dd></div>
        <div><dt className="font-medium text-slate-950">Provider listing</dt><dd>{quote.source}</dd></div>
        <div><dt className="font-medium text-slate-950">Guest capacity</dt><dd>{quote.guest_capacity}</dd></div>

        <div className="border-dashed border-t border-slate-200 pt-4 sm:col-span-2"></div>

      </div>

      <h2 className="text-xl font-semibold text-slate-950"> Fee Information </h2>
      <dl className="mt-6 grid gap-4 text-sm text-slate-700 sm:grid-cols-2">        
        
        <div><dt className="font-medium text-slate-950">Current base nightly average</dt><dd>{dollars.format(quote.current_price_per_night)}</dd></div>
        {quote.provider_total_with_taxes_fees !== null && <div><dt className="font-medium text-slate-950">Provider listed stay total (reference)</dt><dd>{dollars.format(quote.provider_total_with_taxes_fees)}</dd></div>}
        <div><dt className="font-medium text-slate-950">Stay subtotal</dt><dd>{dollars.format(priceBreakdown.baseStayTotal)}</dd></div>
        <div><dt className="font-medium text-slate-950">LikeHome service fee</dt><dd>{dollars.format(priceBreakdown.serviceFee)}</dd></div>
        <div><dt className="font-medium text-slate-950">LikeHome total with service fee</dt><dd>{dollars.format(quote.likehome_reservation_total)}</dd></div>
        <div><dt className="font-medium text-slate-950">Tax</dt><dd>{dollars.format(priceBreakdown.tax)}</dd></div>
        
        
        <div className="border-dashed border-t border-slate-200 pt-4 sm:col-span-2"><dt className="font-semibold text-slate-950">Final booking total</dt><dd className="text-lg font-semibold text-slate-950">{dollars.format(priceBreakdown.finalTotal)} USD</dd></div>
      </dl>

      <p className="mt-5 text-sm text-slate-600">Creating your reservation records a pending LikeHome payment. You will review its persisted amount before completing the internal demo payment step. No card is charged.</p>
    </div>

    <div className="flex flex-col items-center">
    {phase === "booking-error" && <p role="alert" className="rounded-lg border border-red-200 bg-red-50 p-4 text-red-900">{bookingError}</p>}
    <button type="button" disabled={phase === "submitting" || phase === "booking-error"}
      onClick={() => void confirmBooking()}
      className="min-h-12 rounded-md bg-teal-700 px-6 font-semibold text-white hover:bg-teal-800 disabled:cursor-wait disabled:opacity-60">
      {phase === "submitting" ? "Creating booking…" : "Reserve and continue to payment"}
    </button>
    {phase === "booking-error" && <button type="button" onClick={() => void refreshQuote()} className="ml-4 min-h-11 font-medium text-teal-700 underline">Refresh quote</button>}
    </div>

  </div>;
}
