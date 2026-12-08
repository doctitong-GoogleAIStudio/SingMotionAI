package com.aivicventures.singmotion

import android.app.Activity
import com.android.billingclient.api.BillingClient
import com.android.billingclient.api.BillingClientStateListener
import com.android.billingclient.api.BillingFlowParams
import com.android.billingclient.api.BillingResult
import com.android.billingclient.api.PendingPurchasesParams
import com.android.billingclient.api.ProductDetails
import com.android.billingclient.api.Purchase
import com.android.billingclient.api.PurchasesUpdatedListener
import com.android.billingclient.api.QueryProductDetailsParams
import com.android.billingclient.api.QueryPurchasesParams
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlin.coroutines.resume

/**
 * Google Play Billing for the plans (auto-renewing subscriptions) and extra videos (consumable one-time product).
 * The app never grants anything itself: every purchase token goes to the SingMotion server, which checks it with
 * Google Play, adds it to the account, and acknowledges or consumes it.
 */
class Billing(activity: Activity, private val onPurchased: (productId: String, token: String) -> Unit,
              private val onError: (String) -> Unit) : PurchasesUpdatedListener {

    private val client = BillingClient.newBuilder(activity)
        .setListener(this)
        .enablePendingPurchases(PendingPurchasesParams.newBuilder().enableOneTimeProducts().build())
        .enableAutoServiceReconnection()
        .build()

    var products: Map<String, ProductDetails> = emptyMap()
        private set

    suspend fun connect(): Boolean {
        if (client.isReady) return true
        return suspendCancellableCoroutine { cont ->
            client.startConnection(object : BillingClientStateListener {
                override fun onBillingSetupFinished(result: BillingResult) {
                    if (cont.isActive) cont.resume(result.responseCode == BillingClient.BillingResponseCode.OK)
                }

                override fun onBillingServiceDisconnected() {}
            })
        }
    }

    /** Loads prices and offers from Google Play. Products that Play does not know yet are simply missing. */
    suspend fun load(subscriptionIds: List<String>, extraId: String): Map<String, ProductDetails> {
        if (!connect()) return emptyMap()
        val subs = query(subscriptionIds, BillingClient.ProductType.SUBS)
        val inapp = query(listOf(extraId), BillingClient.ProductType.INAPP)
        products = (subs + inapp).associateBy { it.productId }
        return products
    }

    private suspend fun query(ids: List<String>, type: String): List<ProductDetails> {
        if (ids.isEmpty()) return emptyList()
        val params = QueryProductDetailsParams.newBuilder()
            .setProductList(ids.map { QueryProductDetailsParams.Product.newBuilder().setProductId(it).setProductType(type).build() })
            .build()
        return suspendCancellableCoroutine { cont ->
            client.queryProductDetailsAsync(params) { result, details ->
                val list = if (result.responseCode == BillingClient.BillingResponseCode.OK) details.productDetailsList else emptyList()
                if (cont.isActive) cont.resume(list)
            }
        }
    }

    /** Purchases Play still lists (e.g. bought while the app was closed or offline): the server checks them again. */
    suspend fun ownedPurchases(): List<Purchase> {
        if (!connect()) return emptyList()
        val out = mutableListOf<Purchase>()
        for (type in listOf(BillingClient.ProductType.SUBS, BillingClient.ProductType.INAPP)) {
            out += suspendCancellableCoroutine<List<Purchase>> { cont ->
                client.queryPurchasesAsync(QueryPurchasesParams.newBuilder().setProductType(type).build()) { r, list ->
                    if (cont.isActive) cont.resume(if (r.responseCode == BillingClient.BillingResponseCode.OK) list else emptyList())
                }
            }
        }
        return out.filter { it.purchaseState == Purchase.PurchaseState.PURCHASED }
    }

    /** The price as Google Play shows it in the customer's currency, e.g. "₱289.00/month" or "$1.99". */
    fun price(productId: String): String? {
        val p = products[productId] ?: return null
        p.oneTimePurchaseOfferDetails?.let { return it.formattedPrice }
        val phase = baseOffer(p)?.pricingPhases?.pricingPhaseList?.lastOrNull() ?: return null
        return phase.formattedPrice + if (phase.billingPeriod == "P1M") "/month" else ""
    }

    private fun baseOffer(p: ProductDetails) =
        p.subscriptionOfferDetails?.let { offers -> offers.firstOrNull { it.offerId == null } ?: offers.firstOrNull() }

    /** Opens Google Play's purchase sheet. [accountRef] ties the purchase to the signed-in account (no personal data). */
    fun buy(activity: Activity, productId: String, accountRef: String): Boolean {
        val p = products[productId] ?: return false
        val pdp = BillingFlowParams.ProductDetailsParams.newBuilder().setProductDetails(p)
        baseOffer(p)?.let { pdp.setOfferToken(it.offerToken) }
        val params = BillingFlowParams.newBuilder()
            .setProductDetailsParamsList(listOf(pdp.build()))
            .setObfuscatedAccountId(accountRef)
            .build()
        return client.launchBillingFlow(activity, params).responseCode == BillingClient.BillingResponseCode.OK
    }

    override fun onPurchasesUpdated(result: BillingResult, purchases: MutableList<Purchase>?) {
        when (result.responseCode) {
            BillingClient.BillingResponseCode.OK -> purchases.orEmpty().forEach { p ->
                when (p.purchaseState) {
                    Purchase.PurchaseState.PURCHASED -> p.products.firstOrNull()?.let { onPurchased(it, p.purchaseToken) }
                    Purchase.PurchaseState.PENDING ->
                        onError("The payment is pending. Your videos are added as soon as Google Play confirms it.")
                    else -> {}
                }
            }
            BillingClient.BillingResponseCode.USER_CANCELED -> {}
            BillingClient.BillingResponseCode.ITEM_ALREADY_OWNED -> onError("You already have this plan.")
            else -> onError("Google Play could not complete the purchase (${result.debugMessage.ifBlank { "code ${result.responseCode}" }}).")
        }
    }

    fun close() = client.endConnection()
}
