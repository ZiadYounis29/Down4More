import { TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import { of } from 'rxjs';
import { HomeStateService } from '@features/home/home-state.service';
import { AndroidShareService } from './android-share.service';
import { FetchInfoService } from './fetch-info.service';

describe('AndroidShareService', () => {
  let service: AndroidShareService;
  let homeState: HomeStateService;

  beforeEach(() => {
    TestBed.configureTestingModule({
      providers: [
        provideRouter([]),
        {
          provide: FetchInfoService,
          useValue: {
            load: () => of({ kind: 'single', items: [{ id: '1', url: 'https://youtube.com/watch?v=1', title: 'Test', thumbnailUrl: null, durationSec: 60 }], catalog: { qualities: [], videoFormats: [], audioFormats: [], bitrates: [] }, failed: [] }),
          },
        },
      ],
    });
    service = TestBed.inject(AndroidShareService);
    homeState = TestBed.inject(HomeStateService);
  });

  it('shows popup when batch is empty and adds to batch when chosen', () => {
    service.handleIncomingUrls(['https://www.instagram.com/reel/abc123/']);
    expect(service.pendingPromptUrls()).toEqual(['https://www.instagram.com/reel/abc123']);
    expect(homeState.links().length).toBe(0);

    service.addToBatchFromPrompt();
    expect(service.pendingPromptUrls()).toEqual([]);
    expect(homeState.links().length).toBe(1);
  });

  it('skips popup and auto-adds to batch when batch already has an item', () => {
    service.handleIncomingUrls(['https://www.instagram.com/reel/first/']);
    service.addToBatchFromPrompt();
    expect(homeState.links().length).toBe(1);

    service.handleIncomingUrls(['https://www.facebook.com/watch/?v=222']);
    expect(service.pendingPromptUrls()).toEqual([]);
    expect(homeState.links().length).toBe(2);
    expect(homeState.links()[1].url).toBe('https://www.facebook.com/watch?v=222');
    expect(service.batchNotice()).toContain('2 links');
  });

  it('adds webview batch selections without opening prompt', () => {
    service.handleWebViewSelection('https://music.youtube.com/watch?v=song1', 'batch');
    expect(service.pendingPromptUrls()).toEqual([]);
    expect(homeState.links().length).toBe(1);
    expect(homeState.links()[0].url).toBe('https://music.youtube.com/watch?v=song1');
  });
});
