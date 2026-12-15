# Changelog

All notable, unreleased changes to this project will be documented in this file. For the released changes, please visit the [Releases](https://github.com/saleor/saleor/releases) page.

# 3.23.0

### Breaking changes

- Made `refundSettings` field on `RefundSettingsUpdate` mutation nullable to correctly reflect that it can be `null` when errors occur.
- Fix missing denormalization of shipping methods metadata when creating an order.
  - Shipping method metadata is now copied to dedicated order fields (`shipping_method_metadata` and `shipping_method_private_metadata`) during checkout-to-order conversion. This ensures that order metadata remains consistent even if the original shipping method is modified or deleted. As a result, updates made to a shipping method's metadata after order creation will no longer be reflected in the order's `shippingMethod.metadata` field.
  - Shipping method metadata is now also denormalized during draft order finalization, ensuring consistent behavior across all order creation flows.
- Fields `options`, `mount` and `target` are removed from `AppExtension` and `AppManifestExtension` types. Use `mountName`, `targetName` and `settings`
- Deprecate the `hasVariants` field on `ProductType`. This setting is a legacy artifact from the former Simple/Configurable product distinction. Products can have multiple variants regardless of this flag. Previously, it only prevented assigning variant attributes to a product type; this restriction will no longer apply.
- Improved error handling in Federation - #18718 by @NyanKiyoshi

  The type for GraphQL field `representations` in `{ _entities(representations: [_Any!]!) { ... } }` was changed.

  Before: `[_Any]`
  After: `[_Any!]!`

  Make sure to adapt your GraphQL queries if you use the `_entities` query.
- Mutations `channelCreate` and `channelUpdate` now raise GraphQL errors instead `INVALID` when negative `MINUTE`/`HOUR`/`DAY` values are passed.
- `AppInstallInput` for `appInstall` mutation now requires `appName` and `manifestUrl` fields in the schema, matching the validation that was always enforced by the mutation logic.
- Removed Adyen plugin (payment gateway). [Switch to the app](https://docs.saleor.io/developer/app-store/apps/adyen/overview).
- Removed `partial` field from the `Payment` GraphQL type. This field was an Adyen-specific workaround and always returned `false` after the Adyen plugin removal. Ensure you are not relying on this field (on Adyen gateway in general) before upgrading.
- Removed the NP Atobarai payment gateway plugin (`saleor.payment.gateways.np_atobarai`). Use the [App](https://docs.saleor.io/developer/app-store/apps/np-atobarai/overview) instead.
- Removed support for the legacy digital products API - #18952 by @NyanKiyoshi

  Important: digital products are still fully supported in Saleor. Only the legacy,
  undocumented digital content API has been removed, the supported approach is documented here: https://docs.saleor.io/recipes/digital-products
- Product media images from external URLs are now fetched asynchronously via background tasks in `productMediaCreate` and `productBulkCreate` mutations, improving response times. During download, the API returns HTTP 503 for the media image.
- Shipping-zone-based stock filtering is deprecated and will be removed in a future release. A new `useLegacyShippingZoneStockAvailability` shop setting controls the behavior: when disabled, stock availability across checkouts, orders, and product queries is resolved via the direct warehouse-channel link instead of shipping zones.

### GraphQL API

- Added `deprecationReason` field to the `App` and `Manifest` types, and a new `appSelfUpdate` mutation that lets an app set it on itself. An app declares it in its manifest (`deprecationReason`) and/or sets it at any time via `appSelfUpdate`; staff users cannot set it through `appUpdate`. Pass a blank value to `appSelfUpdate` to clear it; omitting the field or passing `null` leaves it unchanged. Values longer than 2048 characters are truncated rather than rejected. A deprecated app keeps working exactly as before - the field is informational and is surfaced in the dashboard.
- Added `identifier` field to the `Webhook` type. It holds an app-provided, stable identifier that is unique per app. It can be set through the app manifest (`webhooks[].identifier`) and the `webhookCreate`/`webhookUpdate` mutations.
- Added `Shop.allowStorefrontTraffic` field and `ShopSettingsInput.allowStorefrontTraffic` input. When disabled, only apps and staff users may call the GraphQL API directly; anonymous requests and non-staff customers are rejected with HTTP 401 and the `STOREFRONT_TRAFFIC_NOT_ALLOWED` error code.
- Gift cards support as payment method within Transaction API (read more in the [docs](https://docs.saleor.io/developer/gift-cards#using-gift-cards-in-checkout)).
- `Attribute` fields `name`, `slug` and `type` are now non-nullable in schema.
- Added new scalar `NonNegativeInt` which allows integer values greater than or equal to zero.
- Scalars `Minute`, `Hour` and `Day` now inherit from `NonNegativeInt`, which mean GraphQL disallows negative values for time units.
- Removed `partial` field from the `Payment` GraphQL type.
- Added sorting and filtering support for `transactions` query:
  - sort by `CREATED_AT`, `MODIFIED_AT`;
  - filter by `createdAt`, `modifiedAt` date ranges and by transaction events (`type`, `createdAt`).
- Added `PasswordLoginMode` setting to control password-based authentication. When set to `DISABLED`, all password authentication mutations (`tokenCreate`, `setPassword`, `passwordChange`, `requestPasswordReset`, `tokenRefresh`) return errors. When set to `CUSTOMERS_ONLY`, staff users who log in with a password are treated as customers without staff
permissions.
- `staffDelete` mutation now always deletes the staff user. Previously, staff members with existing orders were only deactivated (`is_staff` set to `False`); now they are fully removed regardless of order history.
- Add `giftCardBalanceAdjust` mutation to change a gift card balance by a signed delta atomically.
- Add customer restriction for gift cards: `assignedTo`/`assignedToEmail` fields, `giftCardAssignUser`/`giftCardUnassignUser` mutations, `assignedTo` on `GiftCardCreateInput`, and `assignedTo` gift card filter. Restricted cards can only be used by the assigned customer at checkout, in both the `checkoutAddPromoCode` and the `transactionInitialize` (`saleor.io.gift-card-payment-gateway`) flows. A card used by a payment transaction cannot be assigned or reassigned.
- Added `Order.transactionSummaries` field returning a `TransactionSummary` per payment transaction that moved any money. Unlike `Order.transactions` it requires no permission, so storefronts can show the payment history of an order; it exposes only `createdAt`, `paymentMethodDetails` and the amounts, with the card digits and expiration date stripped.
- Deprecated the `MANAGE_OBSERVABILITY` permission (`PermissionEnum`). The observability feature is no longer supported and the permission will be removed in Saleor 3.24.
- Added `ID` sort field to `ProductVariantSortField`. Sorting by the variant primary key gives a stable order and stable cursors, unlike `LAST_MODIFIED_AT`, whose value changes when a variant is updated during pagination.
- Sorting products by a numeric attribute (`products(sortBy: { attributeId: ... })`) now orders by the numeric value instead of its string representation, so `10` no longer sorts before `9`. The pagination cursor for attribute-sorted product lists gained a fourth field, so cursors issued before this change are rejected with `Received cursor is invalid`; a client paginating across the deploy must restart from the first page.
- Added `externalReference` support to `Category`. Categories can now be created with an external reference, looked up using `category(externalReference: ...)`, and updated or deleted by external reference instead of ID. The reference can also be changed or cleared through `categoryUpdate`.
- Added `externalReference` support to `Promotion`. Promotions can now be created with an external reference, looked up using `promotion(externalReference: ...)`, and updated or deleted by external reference instead of ID. The reference can also be changed or cleared through `promotionUpdate`.
- Added `externalReference` support to `Collection`. Collections can now be created with an external reference, looked up using `collection(externalReference: ...)`, and updated or deleted by external reference instead of ID. The reference can also be changed or cleared through `collectionUpdate`.
- Added `promoCodeDetails` field to `CheckoutError`, `OrderError` and `OrderCreateFromCheckoutError`, explaining why a voucher or gift card code was rejected. It returns a `PromoCodeRejectionReason` (e.g. `EXPIRED`, `USAGE_LIMIT_REACHED`, `MIN_SPENT_NOT_REACHED`, `NO_ELIGIBLE_PRODUCTS`) plus `minSpent` / `minCheckoutItemsQuantity` where relevant. It is reported by `checkoutAddPromoCode`, `checkoutComplete`, `orderCreateFromCheckout`, `draftOrderCreate`, `draftOrderUpdate`, `draftOrderComplete` and `Order.errors`.
- Added `externalReference` support to `Voucher`. Vouchers can now be created with an external reference, looked up using `voucher(externalReference: ...)`, and updated or deleted by external reference instead of ID. The reference can also be changed or cleared through `voucherUpdate`.
- Added `externalReference` filter to `products(where: ...)`. Supports `eq` and `oneOf`, allowing products to be fetched in batch by their external references.
- Added `externalReference` filter to `attributes(where: ...)`. Supports `eq` and `oneOf`, allowing attributes to be fetched in batch by their external references.
- `updateMetadata`, `updatePrivateMetadata`, `deleteMetadata` and `deletePrivateMetadata` now accept `externalReference` together with `type` (`ExternalReferenceTypeEnum`) as an alternative to `id`. Supported types: `Attribute`, `Category`, `Collection`, `Order`, `Product`, `ProductVariant`, `Promotion`, `Voucher` and `Warehouse`. The `id` argument is no longer required.
- `stockBulkUpdate` results now echo `variantExternalReference` and `warehouseExternalReference` from the corresponding input row, including rows that failed, so results can be matched with the input.
- Added per-channel availability toggle for product variants that preserves pricing:
  - New `ProductVariantChannelListing.isAvailableForPurchase` field (staff/app only).
  - New `productVariantChannelListingAvailabilityUpdate` mutation to toggle it without resending prices.
  - New `isAvailableForPurchase` input field on `ProductVariantChannelListingAddInput` (used by `productVariantChannelListingUpdate`, `productVariantBulkCreate` and `productVariantBulkUpdate.channelListings.create`) and on `ChannelListingUpdateInput` (`productVariantBulkUpdate.channelListings.update`). Omitting it, or passing `null`, keeps the current value.
  - A listing with `isAvailableForPurchase: false` behaves exactly as if the variant had no listing in that channel: it is hidden from customers, excluded from the product price range, and cannot be added to a checkout or an order. Its `price`, `costPrice` and `priorPrice` are kept, so re-enabling it restores the original prices. Previously the only way to make a variant unavailable was `productChannelListingUpdate(removeVariants:)`, which deletes the listing and its prices.
  - Existing listings and newly created ones default to `true`, so behaviour is unchanged unless the flag is set.
- Added a publication window to product variant channel listings, so a variant can be shown and sold in a channel only within a given time range:
  - New `ProductVariantChannelListing.publishedAt` and `unpublishedAt` fields (staff/app only).
  - New `publishedAt` and `unpublishedAt` input fields on `ProductVariantChannelListingAddInput` (used by `productVariantChannelListingUpdate`, `productVariantBulkCreate`, `productBulkCreate` variants and `productVariantBulkUpdate.channelListings.create`) and on `ChannelListingUpdateInput` (`productVariantBulkUpdate.channelListings.update`). Omitting a field keeps the current value; `null` removes that date. `unpublishedAt` must be later than `publishedAt`, otherwise an `INVALID` error is returned on `unpublishedAt`.
  - Before `publishedAt` and from `unpublishedAt` on, the listing behaves as if `isAvailableForPurchase` were `false`: the variant is hidden from customers, excluded from the product price range, and cannot be added to a checkout or an order. A listing without dates behaves as before.
  - When a window opens or closes, a periodic task marks the product's discounted price for recalculation and sends `PRODUCT_VARIANT_UPDATED`, so apps can update their copy of the variant without polling. The interval is set with the `BEAT_VARIANT_PUBLICATION_WINDOW_SCHEDULE` environment variable (default: 60 seconds).
- Added `sizeRounding` argument to thumbnail fields: `User.avatar`, `Product.thumbnail`, `ProductMedia.url`, `ProductImage.url`, `OrderLine.thumbnail`, `Category.backgroundImage`, `Collection.backgroundImage`, `AppBrandLogo.default` and `AppManifestBrandLogo.default`. Thumbnails are generated only in the available sizes (32, 64, 128, 256, 512, 1024, 2048, 4096); a requested `size` outside that list is matched to one of them. `NEAREST` (default) keeps the current behavior and returns the closest size, which may be smaller than requested (e.g. `1500` returns `1024`). `UP` returns the smallest available size not smaller than requested (e.g. `1500` returns `2048`), so the image does not look blurry when displayed at the requested size.
- Added `externalReference` filter to `productVariants(where: ...)`. Supports `eq` and `oneOf`, allowing product variants to be fetched in batch by their external references.
- Added `externalReference` support to `ProductMedia`. Product media can now be created with an external reference, and updated or deleted by external reference instead of ID. The reference can also be changed or cleared through `productMediaUpdate`.
- Mutations that so far identified their target object only by ID now also accept its external reference. Exactly one identifier must be given; the ID arguments are no longer required.
  - Channel listings: `productChannelListingUpdate`, `productVariantChannelListingUpdate`, `productVariantChannelListingAvailabilityUpdate`, `collectionChannelListingUpdate` and `voucherChannelListingUpdate` accept `externalReference`.
  - Stocks: `productVariantStocksCreate`, `productVariantStocksUpdate` and `productVariantStocksDelete` accept `variantExternalReference`.
  - Translations: `productTranslate`, `productVariantTranslate`, `categoryTranslate`, `collectionTranslate`, `voucherTranslate`, `promotionTranslate`, `attributeTranslate` and `attributeValueTranslate` accept `externalReference`.
  - Discounts: `voucherCataloguesAdd` and `voucherCataloguesRemove` accept `externalReference`; `promotionRuleCreate` accepts `promotionExternalReference` in its input.
  - Collections: `collectionAddProducts`, `collectionRemoveProducts` and `collectionReorderProducts` accept `collectionExternalReference`.
  - Errors for an invalid or unknown ID keep their current `field`: `voucherId` in `voucherCataloguesAdd` / `voucherCataloguesRemove` and `id` in `productVariantStocksCreate` / `productVariantStocksUpdate` / `productVariantStocksDelete`. Errors for an external reference are reported on the external reference argument (e.g. `externalReference`, `variantExternalReference`).
- Added `metadata` and `privateMetadata` to `WarehouseCreateInput`, `WarehouseUpdateInput`, `AttributeCreateInput`, `AttributeUpdateInput`, `PromotionCreateInput`, `PromotionUpdateInput` and `VoucherInput`, so warehouses, attributes, promotions and vouchers can get metadata in the same create/update call (including `attributeBulkCreate` and `attributeBulkUpdate`). Given keys are added or overwritten; other existing keys are kept.
- Product inputs and catalogue mutations can now reference categories, collections and products by external reference instead of ID:
  - `productCreate`, `productUpdate` and `productBulkCreate` accept `categoryExternalReference` and `collectionExternalReferences`. Each replaces its ID counterpart (`category`, `collections`), so passing both returns an `INVALID` error.
  - `categoryCreate` accepts `parentExternalReference` instead of `parent`.
  - `collectionAddProducts` and `collectionRemoveProducts` accept `productExternalReferences` instead of `products`; exactly one of them must be given, and `products` is no longer required.
  - Unknown references return a `NOT_FOUND` error on the external reference field, one per missing reference.

### Webhooks

- Deprecated the `OBSERVABILITY` webhook event type (`WebhookEventTypeEnum`, `WebhookEventTypeAsyncEnum`, `WebhookSampleEventTypeEnum`). The observability feature is no longer supported and the event will be removed in Saleor 3.24.
- For order webhook events, sync webhooks (such as `ORDER_CALCULATE_TAXES` and `ORDER_FILTER_SHIPPING_METHODS`) are no longer pre-fired before sending async webhook events. Sync webhooks are now only triggered when their data is actually requested, improving performance and decoupling async event delivery from sync webhook execution.
-  Building payloads for webhook order events (including draft orders and fulfillments) is now delegated to a separate background task. This speeds up the execution of most order mutations by deferring the expensive payload serialization out of the request path.
- Added `payloadGeneration` to `Webhook`, `WebhookCreateInput`, `WebhookUpdateInput` and the manifest webhook entry, with the new `WebhookPayloadGenerationEnum` (`DEFERRED`, `IMMEDIATE`). A deferred payload reflects the object's state when the background task runs, so an app whose integration applies every delivery in sequence (for example each `ORDER_METADATA_UPDATED`) can set `IMMEDIATE` on its webhook to have the payload built in the request, as before 3.23, at the cost of a slower request for that webhook. Existing webhooks default to `DEFERRED`.
- Added `idempotencyKey` field to the `TransactionChargeRequested`, `TransactionRefundRequested` and `TransactionCancelationRequested` subscription payloads. Saleor's delivery retries of a requested action carry the same key, so an app can pass it to its payment provider to avoid performing the action twice.
- `setPassword` now sends `ACCOUNT_CONFIRMED` and `CUSTOMER_UPDATED` (`STAFF_UPDATED` for staff users) when it confirms a previously unconfirmed account. `confirmAccount` now also sends `CUSTOMER_UPDATED` (`STAFF_UPDATED` for staff users) together with `ACCOUNT_CONFIRMED`. Apps that sync `isConfirmed` now receive every confirmation.

### Explicit delivery options
 - Introduced `deliveryOptionsCalculate` mutation to give storefronts explicit, deterministic control over when shipping webhook calls happen. Previously `SHIPPING_LIST_METHODS_FOR_CHECKOUT` and `CHECKOUT_FILTER_SHIPPING_METHODS` webhooks were fired implicitly, inside checkout mutations (e.g., on address change) and while resolving query fields, causing unpredictable latency, uncontrolled webhook traffic, and increased costs. Developers can now decide exactly when to fetch delivery options by calling `deliveryOptionsCalculate`, which returns a list of `Delivery` objects.

   The selected delivery method is available on the new `Checkout.delivery` field, which replaces the deprecated `Checkout.shippingMethod` and `Checkout.deliveryMethod` fields.

   To help storefronts detect when the delivery method requires attention, two new problem types are introduced in `Checkout.problems`:
   - `CheckoutProblemDeliveryMethodStale`: the currently selected method may be outdated due to checkout changes (e.g., a different shipping address, an applied voucher). This problem does not block checkout completion but triggers re-validation of the delivery method when `checkoutComplete` is called. Calling `deliveryOptionsCalculate` will re-validate the assigned delivery.
   - `CheckoutProblemDeliveryMethodInvalid`: the selected delivery method is no longer valid (e.g., the shipping address no longer falls within it). This problem blocks `checkoutComplete` until a valid delivery method is assigned via `checkoutDeliveryMethodUpdate`.

   See the [upgrading guide](https://docs.saleor.io/upgrade-guides/3-22-to-3-23##explicit-delivery-options-calculation) to learn more.
  - `checkoutDeliveryMethodUpdate` mutation now accepts `CheckoutDelivery` ID as `deliveryMethodId` (ID returned by `deliveryOptionsCalculate` mutation). Usage of `ShippingMethod` ID is deprecated in favor of `CheckoutDelivery` ID.

### EditorJS (Rich Text Editor)

- Made the EditorJS parser stricter. We no longer accept unknown/extra fields. - #18969 by @NyanKiyoshi
- Removed the following deprecated behaviors:

  - `EDITOR_JS_LINK_REL` configuration behavior has changed.
    Links rendered by EditorJS (`<a href="..." rel="...">`) now default to
    `rel="noopener noreferrer"` instead of an empty value.
    Learn more in the [documentation][EDITOR_JS_LINK_REL].
  - `UNSAFE_EDITOR_JS_ALLOWED_URL_SCHEMES` has been removed.
    It's no longer possible to extend the list of allowed URL schemes via settings.

    If you require support for additional URL schemes, open a request:
    https://github.com/saleor/saleor/issues

  (Via #18976 by @NyanKiyoshi)

[EDITOR_JS_LINK_REL]: https://docs.saleor.io/setup/configuration#editor_js_link_rel

### Other changes

- Fix Google OAuth OIDC login failing with `invalid_scope` error when `enable_refresh_token` is enabled. Google does not support the `offline_access` scope; use `access_type=offline` authorization parameter instead. - #18919 by @dnplkndll
- Add `saleor.graphql.field.usage` OTel metric to track GraphQL field resolver call counts. The metric is emitted for deprecated fields (detected automatically) and for fields explicitly opted in with `monitor_usage=True` on a `BaseField` declaration.
- Fix send order confirmation email to staff - #18342 by @Shaokun-X
- Validation on `AppExtension` is now removed. Saleor will accept string values for `mount` and `target` from Manifest during App installation and JSON value for `options` field.
Validation is now performed on the frontend (Dashboard). This change increases velocity of features related to apps and extensions, now Dashboard is only entity that ensures the contract
- Add optional usage telemetry. - #18789 by @wcislo-saleor
- The app can now be installed without providing a `tokenTargetUrl` in the manifest file.
- Removed the setting `JWT_EXPIRE` which allowed to configure Saleor to ignore the JWT token expiration. - #18856 by @NyanKiyoshi
- Removed support for custom `User` DB models in `./manage.py createsuperuser` command. - #18890 by @NyanKiyoshi
- OIDC: When an existing user is claimed by an OIDC provider for the first time, their password is now invalidated to prevent login with stale credentials. This covers the case where a previously deleted staff account is recreated via OIDC.
- Fixed migration `account.0103_create_default_customer_type` to respect `POPULATE_DEFAULTS`; the default customer type is no longer created when defaults are disabled, and the post-migration assignment task skips when none exists.
- Added OpenTelemetry instrumentation for psycopg, Celery, Redis and botocore. Spans for database queries, cache and broker commands, Celery tasks and AWS calls are now emitted alongside Saleor's own spans, with Celery task spans linked to the request that scheduled them. The threading instrumentor is enabled too, so spans created in threads and thread pools, for example S3 calls that boto3 runs in its transfer threads, stay in the trace of the request or task that started them. Outgoing HTTP requests are deliberately not instrumented, because the requests instrumentor would replace the `traceparent` header that apps receive with webhooks, which points at the `webhooks.<event>` span, with its own span. Library instrumentors emit spans only, their metrics are not exported. The set of enabled instrumentors is controlled by the new `TELEMETRY_INSTRUMENTORS` environment variable, which takes a comma-separated list of OpenTelemetry instrumentor entry point names and defaults to `psycopg,celery,redis,botocore,threading`. Set it to an empty string to disable library instrumentation. The OpenTelemetry packages were upgraded to SDK 1.37.0 and instrumentation 0.58b0.
- Fixed slow paginated `products` queries with channel-dependent filters (`isPublished`, `isAvailable`, `isVisibleInListing`, `publishedFrom`, `availableFrom`, `price`) and category filters (`categories`, `category`, `Category.products`). The generated SQL now compares `channel_id` and `category_id` against literal values instead of nested subqueries, so the database picks a plan that stops at the page size instead of scanning every product in the category on each page.
- Fixed automatic checkout completion tasks being published to SQS without a `MessageGroupId`.
- Fixed Celery tasks losing their SQS `MessageGroupId` when retried. Retried webhook deliveries are now published with the group ID they were first published with.
- Fixed password reset links expiring within minutes for anyone with an active session. The token hash included `last_login`, which is updated on every token refresh, so a Dashboard tab refreshing in the background invalidated the link that had just been emailed. A successful reset still invalidates the link, because the password hash remains part of the token.
- Dropped database indexes that were maintained on every write but never used by queries: the trigram index on `Order.search_document`, the trigram index on the user's full name, the trigram index on warehouse address fields (`warehouse_address_search_gin`), and the indexes on `CheckoutDelivery.external_shipping_method_id` and `CheckoutDelivery.built_in_shipping_method_id`.
- Every HTTP request is now traced in a `HTTP <method>` span opened by the outermost ASGI middleware, with the request method, path and response status code as attributes. The span continues the trace context sent with the request, and the `/graphql/` span becomes its child. Work done before or outside of the GraphQL view, such as other middlewares and the thumbnail view, is now part of the request trace instead of starting a separate trace for every database query, cache call or S3 call. The span is marked as an error for 5xx responses. Paths listed in the new `TELEMETRY_UNTRACED_PATHS` environment variable, a comma-separated list that defaults to `/health/`, get no span.

#### Search improvements

- Improved page search with search vectors. Pages can now be searched by slug, title, content, attribute values, and page type information.
- Improve user search. Use search vector functionality to enable searching users by email address, first name, last name, and addresses.
- Improved checkout search with search vectors. The `search_index_dirty` flag is set whenever indexed checkout data changes, and a background task runs every minute to update search vectors for dirty checkouts, processing the oldest first. Search results are returned in order of best match relevance.
- Enhanced search functionality across key entities (products, orders, gift cards, checkouts, pages, and users) with advanced query capabilities:
  - Prefix matching: partial word searches (e.g., "coff" matches "coffee")
  - Boolean operators: `AND`, `OR`, and `-` (NOT) for complex queries
  - Exact phrase matching: use quotation marks `" "` for precise searches
  - Accent-insensitive search: queries automatically normalize diacritical marks, allowing searches to match regardless of accents (e.g., "cafe" matches "café")
  - Relevance-based ranking: exact matches score higher than prefix matches and appear first by default (can be overridden with `sortBy` parameter)
  - New `RANK` sort field available when using search filters to sort by relevance score
- Fixed requests authenticated with an OIDC access token saving `is_staff = false` on the customer's row and triggering a `CUSTOMER_UPDATED` webhook on every call, even when nothing changed. Under bursts of authenticated traffic those writes could stall the database. - #19962 by @stmpn
- Fixed OIDC requests sent at the same time each writing `last_login` and triggering a `CUSTOMER_UPDATED` webhook; only the first one writes it now. Also fixed the 15-minute `last_login` refresh check ignoring whole days, so a user who last logged in 1 day and 10 minutes ago looked like they logged in 10 minutes ago. - #19965 by @stmpn
- Fixed OIDC requests that read a user right after their staff status changed saving `is_staff` again and triggering another user webhook; only the first one saves it now. Also fixed opaque access tokens triggering a `CUSTOMER_UPDATED` webhook on every request from a staff user with no staff rule. - #19967 by @stmpn
- Fixed the `handle_promotion_toggle` Celery task failing with a statement timeout when many promotions, or promotions with broad catalogue predicates, start or end at the same time. The task ran a query collecting the ids of all products covered by the promotions, which it never used. Because the task failed before marking the promotions as notified, every scheduled run retried the same promotions, so `PROMOTION_STARTED`, `PROMOTION_ENDED` and `SALE_TOGGLE` webhooks were not sent and the promotion rules were not marked for discounted price recalculation.

### Direct warehouse-channel stock availability

- Added `useLegacyShippingZoneStockAvailability` setting to `Shop` and `ShopSettingsInput`. When enabled (default for existing installations), stock availability is filtered through shipping zones and the destination address. When disabled stock availability is determined by the direct warehouse-channel link, ignoring shipping zones.
- Checkout mutations (`checkoutCreate`, `checkoutLinesAdd`, `checkoutLinesUpdate`, `checkoutShippingAddressUpdate`, `checkoutCreateFromOrder`) now respect the new setting during stock validation and reservation.
- Order mutations (`draftOrderCreate`, `draftOrderComplete`, `orderLinesCreate`, `orderLineUpdate`) and the fulfillment flow now respect the setting during stock allocation.
- Product filtering by stock availability and `Product.isAvailable` resolver now respect the setting.
- Webhook payloads for checkout and fulfillment events select the warehouse based on the setting.
- Deprecated the `address` argument on `ProductVariant.stocks`, `ProductVariant.quantityAvailable`, and `Product.isAvailable`. When `useLegacyShippingZoneStockAvailability` is disabled, the address argument is ignored.

### Deprecations

- Deprecate the `hasVariants` field on `ProductType`.
- Deprecate export mutations (`exportProducts`, `exportGiftCards`, `exportVoucherCodes`). All data can be fetched via the GraphQL API and parsed into the desired format by apps or external tools.
- Deprecate the export webhook event types emitted by those mutations: `PRODUCT_EXPORT_COMPLETED`, `GIFT_CARD_EXPORT_COMPLETED` and `VOUCHER_CODE_EXPORT_COMPLETED` (`WebhookEventTypeEnum`, `WebhookEventTypeAsyncEnum`, `WebhookSampleEventTypeEnum`), along with the `ProductExportCompleted`, `GiftCardExportCompleted` and `VoucherCodeExportCompleted` subscription types.
- Deprecate `voucher` input field on `DraftOrderInput` and `DraftOrderCreateInput`. Use `voucherCode` instead.
- Deprecate the product rating API. Model ratings with a numeric attribute instead: create a numeric attribute, assign it to the relevant product types, and set the value per product. The following are deprecated:
  - Field `Product.rating`.
  - Input field `rating` on `ProductInput`, `ProductCreateInput` and `ProductBulkCreateInput`.
  - Sort field `RATING` on `ProductOrderField`.
- Deprecate the preorder API. Model pre-sales with regular stock instead: create the planned quantity in a warehouse, or set `trackInventory` to `false` to sell without a stock limit. The following are deprecated:
  - Mutation `productVariantPreorderDeactivate`.
  - Types `PreorderData` (and `ProductVariant.preorder`) and `PreorderThreshold` (and `ProductVariantChannelListing.preorderThreshold`).
  - Input `PreorderSettingsInput` and the `preorder` field on `ProductVariantInput`, `ProductVariantCreateInput`, `ProductVariantBulkCreateInput` and `ProductVariantBulkUpdateInput`.
  - Input field `preorderThreshold` on `ProductVariantChannelListingAddInput` and `ChannelListingUpdateInput`.
  - Filters `hasPreorderedVariants` (`ProductFilterInput`, `ProductWhereInput`) and `isPreorder` (`ProductVariantFilterInput`, `OrderFilterInput`).
  - Error code `PREORDER_VARIANT_CANNOT_BE_DEACTIVATED` on `ProductErrorCode`.
