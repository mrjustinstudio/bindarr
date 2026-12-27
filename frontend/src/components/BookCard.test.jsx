import { describe, expect, test, vi } from 'vitest';
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router';
import BookCard from './BookCard.jsx';

// Component test demonstrating the standard pattern: render under a
// MemoryRouter (BookCard uses <Link>), interact via user-event, and
// assert against the rendered DOM via testing-library queries. No
// fetch mock needed here — BookCard is presentational; its parent
// owns the API. When future tests need fetch, the canonical move is
// `vi.spyOn(global, 'fetch').mockResolvedValue(...)` in a beforeEach.

function renderCard(props = {}) {
  const book = {
    id: 7,
    title: 'Hyperion',
    author: 'Dan Simmons',
    author_id: 11,
    monitored: false,
    status: 'wanted',
    has_ebook: false,
    has_audiobook: false,
    has_comic: false,
    has_magazine: false,
    cover_url: null,
    ...props.book,
  };
  return render(
    <MemoryRouter>
      <BookCard book={book} {...props} />
    </MemoryRouter>,
  );
}

describe('<BookCard />', () => {
  test('renders the title and author by default', () => {
    renderCard();
    expect(screen.getByText('Hyperion')).toBeInTheDocument();
    expect(screen.getByText('Dan Simmons')).toBeInTheDocument();
  });

  test('hides the author line when showAuthor is false', () => {
    renderCard({ showAuthor: false });
    expect(screen.getByText('Hyperion')).toBeInTheDocument();
    expect(screen.queryByText('Dan Simmons')).not.toBeInTheDocument();
  });

  test('clicking the card body calls onClick', async () => {
    const onClick = vi.fn();
    renderCard({ onClick });
    // The title is wrapped in a <Link> with stopPropagation so clicks
    // navigate to /books/:id instead of opening the drawer. Clicking
    // the cover placeholder area is the route to the card-level
    // onClick — which is the operator's "open drawer" gesture.
    await userEvent.click(screen.getByText('No cover'));
    expect(onClick).toHaveBeenCalledTimes(1);
  });

  test('select checkbox stops click propagation so it does not trigger onClick', async () => {
    const onClick = vi.fn();
    const onToggleSelect = vi.fn();
    renderCard({ onClick, onToggleSelect, selected: false });
    // The select control is a <button> with the "Select" tooltip when
    // unselected. Click it; onToggleSelect should fire and onClick
    // should not, because the handler stops propagation.
    await userEvent.click(screen.getByTitle('Select'));
    expect(onToggleSelect).toHaveBeenCalledTimes(1);
    expect(onClick).not.toHaveBeenCalled();
  });

  test('monitor button reflects the current monitored state', () => {
    renderCard({ onToggleMonitor: () => {}, book: { monitored: true } });
    // Title swaps based on the flag — the visible button announces
    // the *next* action ("Unmonitor"), not the current state, which
    // matches the project's label convention elsewhere.
    expect(screen.getByTitle('Unmonitor this book')).toBeInTheDocument();
  });
});
