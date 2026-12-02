def test_full_save(user):
    # ruleid: django-user-full-save
    user.save()


def test_full_save_staff_user(staff_user):
    # ruleid: django-user-full-save
    staff_user.save()


def test_full_save_context_user(info):
    # ruleid: django-user-full-save
    info.context.user.save()


def test_ok_update_fields(user):
    # ok: django-user-full-save
    user.save(update_fields=["first_name", "updated_at"])


def test_ok_force_insert(user):
    # ok: django-user-full-save
    user.save(force_insert=True)


def test_ok_other_model(order):
    # ok: django-user-full-save
    order.save()


def test_avatar_delete(user):
    # ruleid: django-user-avatar-delete-full-save
    user.avatar.delete()


def test_ok_avatar_delete_without_save(user):
    # ok: django-user-avatar-delete-full-save
    user.avatar.delete(save=False)
