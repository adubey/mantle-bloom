import numpy as np

from app.quasistatic import column_gpe_anomaly_n_per_m, solve_quasistatic_contacts


def test_column_gpe_anomaly_is_zero_for_the_reference_column():
    result = column_gpe_anomaly_n_per_m(
        np.array([20_000.0, 30_000.0]),
        np.array([3_250.0, 3_250.0]),
        300_000.0,
        asthenosphere_density_kg_per_m3=3_250.0,
    )

    assert result == 0.0


def test_column_gpe_anomaly_uses_one_shared_compensation_plane():
    upper = column_gpe_anomaly_n_per_m(
        np.array([10_000.0]),
        np.array([3_300.0]),
        300_000.0,
        asthenosphere_density_kg_per_m3=3_250.0,
    )
    deeper = column_gpe_anomaly_n_per_m(
        np.array([10_000.0, 10_000.0]),
        np.array([3_250.0, 3_300.0]),
        300_000.0,
        asthenosphere_density_kg_per_m3=3_250.0,
    )

    assert upper > deeper > 0.0


def test_zero_load_and_no_resistance_selects_zero_rate():
    result = solve_quasistatic_contacts(np.zeros((3, 3)), np.zeros(3))

    np.testing.assert_array_equal(result.omega, np.zeros(3))
    np.testing.assert_array_equal(result.residual_torque_nm, np.zeros(3))


def test_unbalanced_torque_is_reported_instead_of_becoming_motion():
    torque = np.array([0.0, 0.0, 12.0])
    result = solve_quasistatic_contacts(np.zeros((3, 3)), torque)

    np.testing.assert_array_equal(result.omega, np.zeros(3))
    np.testing.assert_array_equal(result.residual_torque_nm, -torque)


def test_contact_force_is_equal_opposite_and_changes_both_plate_rates():
    drag = np.eye(2)
    torque = np.array([1.0, -1.0])
    contact_torque = np.array([[-1.0], [1.0]])
    closing_map = np.array([[1.0, -1.0]])

    result = solve_quasistatic_contacts(drag, torque, contact_torque, closing_map, np.array([5.0]))

    assert result.converged
    assert result.contact_force_n_per_m[0] == 1.0
    np.testing.assert_allclose(result.omega, [0.0, 0.0], atol=1e-12)
    assert result.closing_rate[0] <= 1e-12
    np.testing.assert_allclose(contact_torque[:, 0].sum(), 0.0, atol=0.0)
    np.testing.assert_allclose(result.residual_torque_nm, [0.0, 0.0], atol=1e-12)


def test_contact_at_capacity_yields_and_leaves_excess_closing_motion():
    result = solve_quasistatic_contacts(
        np.eye(2),
        np.array([1.0, -1.0]),
        np.array([[-1.0], [1.0]]),
        np.array([[1.0, -1.0]]),
        np.array([0.5]),
    )

    assert result.converged
    assert result.contact_force_n_per_m[0] == 0.5
    np.testing.assert_allclose(result.omega, [0.5, -0.5], atol=1e-12)
    assert result.closing_rate[0] > 0.0
    np.testing.assert_allclose(result.residual_torque_nm, [0.0, 0.0], atol=1e-12)


def test_si_scale_contact_compliance_is_not_lost_to_absolute_epsilon():
    result = solve_quasistatic_contacts(
        np.eye(2) * 1e27,
        np.array([1e21, -1e21]),
        np.array([[-1e13], [1e13]]),
        np.array([[2e-4, -2e-4]]),
        np.array([5e12]),
        rate_tolerance=1e-18,
    )

    assert result.converged
    assert 0.0 < result.contact_force_n_per_m[0] < 5e12
    assert abs(result.closing_rate[0]) <= 1e-18


def test_incremental_contact_updates_match_full_rate_recomputation():
    drag = np.array([[4.0, 0.5, 0.0], [0.5, 3.0, 0.2], [0.0, 0.2, 2.0]])
    torque = np.array([2.0, -1.0, 0.5])
    contact_torque = np.array([[-1.0, 0.0], [1.0, -1.0], [0.0, 1.0]])
    closing_map = np.array([[1.0, -1.0, 0.0], [0.0, 1.0, -1.0]])
    capacity = np.array([3.0, 2.0])

    response = np.linalg.lstsq(drag, contact_torque, rcond=None)[0]
    free = np.linalg.lstsq(drag, torque, rcond=None)[0]
    force = np.zeros(2)
    omega = free.copy()
    compliance = closing_map @ response
    for _ in range(1000):
        for index in range(2):
            rate = closing_map[index] @ omega
            slope = compliance[index, index]
            if slope < 0.0:
                force[index] = np.clip(force[index] + rate / -slope, 0.0, capacity[index])
                omega = free + response @ force
        closing = closing_map @ omega
        at_zero = force <= max(1e-12, capacity.max() * 1e-12)
        at_cap = force >= capacity - max(1e-12, capacity.max() * 1e-12)
        violation = np.where(at_zero, np.maximum(closing, 0.0), 0.0)
        violation = np.where(at_cap, np.maximum(-closing, 0.0), violation)
        violation = np.where(~(at_zero | at_cap), np.abs(closing), violation)
        if violation.max() <= 1e-12:
            break

    result = solve_quasistatic_contacts(drag, torque, contact_torque, closing_map, capacity)

    assert result.converged
    np.testing.assert_allclose(result.omega, omega, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(result.contact_force_n_per_m, force, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(result.closing_rate, closing_map @ omega, atol=1e-12)


def test_contact_solver_includes_fixed_plate_closing_rate_offset():
    result = solve_quasistatic_contacts(
        np.eye(1),
        np.array([0.0]),
        np.array([[-1.0]]),
        np.array([[1.0]]),
        np.array([1.0]),
        closing_rate_offset=np.array([0.5]),
    )

    assert result.converged
    assert result.contact_force_n_per_m[0] == 0.5
    np.testing.assert_allclose(result.omega, [-0.5], atol=1e-12)
    np.testing.assert_allclose(result.closing_rate, [0.0], atol=1e-12)


def test_solve_is_invariant_to_uniform_si_magnitude_scaling():
    base_drag = np.array([[1.0, 0.0], [0.0, 1e-6]])
    base_torque = np.array([2.0, -3.0e-6])
    contact_torque = np.array([[-1.0], [1.0e-6]])
    closing_map = np.array([[1.0, -1.0]])
    capacity = np.array([10.0])

    unit = solve_quasistatic_contacts(base_drag, base_torque, contact_torque, closing_map, capacity)
    scale = 1e34
    scaled = solve_quasistatic_contacts(
        base_drag * scale,
        base_torque * scale,
        contact_torque * scale,
        closing_map,
        capacity,
    )

    assert unit.converged and scaled.converged
    np.testing.assert_allclose(scaled.omega, unit.omega, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(scaled.contact_force_n_per_m, unit.contact_force_n_per_m, rtol=1e-12, atol=1e-12)
    np.testing.assert_allclose(scaled.closing_rate, unit.closing_rate, atol=1e-12)
    np.testing.assert_allclose(scaled.residual_torque_nm / scale, unit.residual_torque_nm, atol=1e-12)


def test_zero_drag_matrix_with_contacts_returns_zero_rate():
    torque = np.array([1.0, -1.0])
    contact_torque = np.array([[-1.0], [1.0]])
    closing_map = np.array([[1.0, -1.0]])
    result = solve_quasistatic_contacts(np.zeros((2, 2)), torque, contact_torque, closing_map, np.array([5.0]))

    assert result.converged
    np.testing.assert_array_equal(result.omega, np.zeros(2))
    np.testing.assert_array_equal(result.contact_force_n_per_m, np.zeros(1))
    np.testing.assert_array_equal(result.residual_torque_nm, -torque)
